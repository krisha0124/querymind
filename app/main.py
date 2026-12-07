import logging
from contextlib import asynccontextmanager
from functools import partial
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.config import Settings, get_settings
from app.executor import execute_readonly
from app.llm import GeminiSQLGenerator, LLMError
from app.pipeline import PipelineResult, answer_question
from app.schema import SchemaInfo, load_schema

log = logging.getLogger("querymind")


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    if not hasattr(app.state, "schema"):
        app.state.schema = load_schema(settings.database_url, settings.allowed_tables, settings.denied_columns)
        log.info("loaded schema for tables: %s", ", ".join(sorted(app.state.schema.tables)))
    if not hasattr(app.state, "generator"):
        app.state.generator = GeminiSQLGenerator(model=settings.llm_model, api_key=settings.gemini_api_key,
                                                 timeout_s=settings.llm_timeout_s)
    if not hasattr(app.state, "executor"):
        app.state.executor = partial(
            execute_readonly, settings.database_url,
            max_rows=settings.max_rows, timeout_ms=settings.statement_timeout_ms,
        )
    yield


app = FastAPI(title="QueryMind", description="Natural-language to SQL over an e-commerce database", lifespan=lifespan)

STATIC_DIR = Path(__file__).parent / "static"
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/", include_in_schema=False)
def ui() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


class QueryRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000, examples=["Top 5 customers by total spend in 2025"])


class AttemptOut(BaseModel):
    sql: str | None
    error: str | None


class QueryResponse(BaseModel):
    status: str
    question: str
    sql: str | None
    sql_pretty: str | None
    columns: list[str]
    rows: list[list]
    row_count: int
    truncated: bool
    reasons: list[str]
    attempts: list[AttemptOut]


def _to_response(r: PipelineResult) -> QueryResponse:
    return QueryResponse(
        status=r.status, question=r.question, sql=r.sql, sql_pretty=r.sql_pretty, columns=r.columns, rows=r.rows,
        row_count=len(r.rows), truncated=r.truncated, reasons=r.reasons,
        attempts=[AttemptOut(sql=a.sql, error=a.error) for a in r.attempts],
    )


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/info")
def info(settings: Settings = Depends(get_settings)) -> dict:
    return {"model": settings.llm_model, "max_rows": settings.max_rows, "max_retries": settings.max_retries,
            "statement_timeout_ms": settings.statement_timeout_ms}


@app.get("/schema")
def schema(request: Request) -> dict:
    s: SchemaInfo = request.app.state.schema
    return {"tables": s.tables, "foreign_keys": [list(fk) for fk in s.foreign_keys]}


@app.post("/query", response_model=QueryResponse)
def query(body: QueryRequest, request: Request, settings: Settings = Depends(get_settings)) -> QueryResponse:
    state = request.app.state
    try:
        result = answer_question(
            body.question, state.schema, state.generator, state.executor,
            max_rows=settings.max_rows, max_retries=settings.max_retries,
            max_question_chars=settings.max_question_chars,
        )
    except LLMError as e:
        raise HTTPException(status_code=e.status, detail=str(e)) from e
    log.info("question=%r status=%s attempts=%d", body.question, result.status, len(result.attempts))
    return _to_response(result)
