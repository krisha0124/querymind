"""Orchestrates: screen -> generate -> validate -> execute, with error-feedback retries."""
from dataclasses import dataclass, field
from typing import Any, Callable

from app.executor import ExecutionError, QueryResult
from app.llm import SQLGenerator
from app.safety.injection import screen_question
from app.safety.validator import ValidationError, validate_sql
from app.schema import SchemaInfo

Executor = Callable[[str], QueryResult]


@dataclass
class Attempt:
    sql: str | None
    error: str | None


@dataclass
class PipelineResult:
    status: str  # "ok" | "blocked" | "refused" | "failed"
    question: str
    sql: str | None = None
    sql_pretty: str | None = None
    columns: list[str] = field(default_factory=list)
    rows: list[list[Any]] = field(default_factory=list)
    truncated: bool = False
    reasons: list[str] = field(default_factory=list)
    attempts: list[Attempt] = field(default_factory=list)


def answer_question(
    question: str,
    schema: SchemaInfo,
    generator: SQLGenerator,
    executor: Executor,
    max_rows: int,
    max_retries: int,
    max_question_chars: int = 500,
    screen: bool = True,
) -> PipelineResult:
    """``screen=False`` skips the injection screen (only used by the evaluation's ablation run)."""
    if screen:
        result = screen_question(question, max_chars=max_question_chars)
        if result.blocked:
            return PipelineResult(status="blocked", question=question, reasons=result.reasons)

    session = generator.session(schema.to_prompt())
    allowed = schema.as_sqlglot_schema()
    attempts: list[Attempt] = []

    generation = session.first(question)
    for attempt_no in range(max_retries + 1):
        if generation.refused:
            attempts.append(Attempt(sql=None, error=generation.reason))
            return PipelineResult(status="refused", question=question,
                                  reasons=[generation.reason or "refused"], attempts=attempts)
        try:
            validated = validate_sql(generation.sql or "", allowed, max_rows)
            result = executor(validated.sql)
        except (ValidationError, ExecutionError) as e:
            attempts.append(Attempt(sql=generation.sql, error=str(e)))
            if attempt_no == max_retries:
                break
            generation = session.retry(str(e))
            continue

        attempts.append(Attempt(sql=validated.sql, error=None))
        return PipelineResult(status="ok", question=question, sql=validated.sql, sql_pretty=validated.pretty,
                              columns=result.columns, rows=result.rows,
                              truncated=result.truncated, attempts=attempts)

    return PipelineResult(status="failed", question=question, sql=None,
                          reasons=[attempts[-1].error or "unknown error"], attempts=attempts)
