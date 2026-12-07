"""Executes validated SQL as a read-only role, inside a read-only transaction,
with a server-side statement timeout and a hard cap on rows fetched."""
from dataclasses import dataclass
from typing import Any

import psycopg
from psycopg import sql as psql


class ExecutionError(Exception):
    pass


@dataclass
class QueryResult:
    columns: list[str]
    rows: list[list[Any]]
    truncated: bool


def execute_readonly(database_url: str, query: str, max_rows: int, timeout_ms: int) -> QueryResult:
    try:
        with psycopg.connect(database_url, autocommit=False) as conn:
            conn.read_only = True
            with conn.cursor() as cur:
                cur.execute(psql.SQL("SET LOCAL statement_timeout = {}").format(psql.Literal(int(timeout_ms))))
                cur.execute(query)
                columns = [d.name for d in cur.description or []]
                rows = cur.fetchmany(max_rows + 1)
            conn.rollback()
    except psycopg.errors.QueryCanceled as e:
        raise ExecutionError(f"query exceeded the {timeout_ms} ms timeout") from e
    except psycopg.Error as e:
        raise ExecutionError(str(e).strip().splitlines()[0]) from e

    truncated = len(rows) > max_rows
    return QueryResult(
        columns=columns,
        rows=[[_jsonable(v) for v in r] for r in rows[:max_rows]],
        truncated=truncated,
    )


def _jsonable(v: Any) -> Any:
    if v is None or isinstance(v, (int, float, str, bool)):
        return v
    return str(v)
