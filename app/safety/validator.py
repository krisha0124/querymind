"""SQL validation with sqlglot.

Every query the model produces is parsed into an AST and checked before it is
allowed near the database:

1. exactly one statement, and it must be a read-only query (SELECT / UNION / CTE);
2. no write, DDL, locking, SELECT INTO, or COPY nodes anywhere in the tree;
3. every table must be on the allow-list (CTE names excepted), with no schema
   or catalog qualifiers (blocks pg_catalog / information_schema probes);
4. every column must resolve against the *allowed* schema - denied columns are
   simply absent from it, so they fail to resolve, and ``SELECT *`` expands only
   to allowed columns;
5. a deny-list of dangerous functions (pg_sleep, file access, dblink, ...);
6. a LIMIT no larger than ``max_rows`` is enforced.

The validator returns the rewritten, fully qualified SQL; that - not the raw
model output - is what gets executed.
"""
import re
from dataclasses import dataclass

import sqlglot
from sqlglot import exp
from sqlglot.errors import OptimizeError, ParseError
from sqlglot.optimizer.qualify import qualify

DIALECT = "postgres"

_FORBIDDEN_NODES: tuple[type[exp.Expression], ...] = tuple(
    getattr(exp, name)
    for name in (
        "Insert", "Update", "Delete", "Merge", "Drop", "Create", "Alter", "TruncateTable",
        "Command", "Copy", "Grant", "Revoke", "Set", "Transaction", "Commit", "Rollback",
        "Into", "Lock", "Use", "Pragma", "Analyze", "Kill",
    )
    if hasattr(exp, name)
)

_DENIED_FUNCTION_PREFIXES = ("pg_", "lo_", "dblink", "set_config", "current_setting", "query_to_xml",
                             "txid_", "inet_server", "version")
_DENIED_FUNCTIONS = {"currentuser", "sessionuser", "current_user", "session_user"}


class ValidationError(Exception):
    """Raised when generated SQL fails a safety check. The message is fed back to the model."""


@dataclass
class ValidatedQuery:
    sql: str            # fully qualified SQL that is executed
    tables: list[str]
    limit_applied: int
    pretty: str = ""    # same query, formatted for people to read


_SIMPLE_IDENT = re.compile(r"^[a-z_][a-z0-9_]*$")
_KEYWORDS = {k.upper() for k in sqlglot.tokens.Tokenizer.KEYWORDS}


def readable_sql(tree: exp.Expression) -> str:
    """Pretty-print with quotes dropped from identifiers that don't need them."""
    tree = tree.copy()
    for ident in tree.find_all(exp.Identifier):
        if _SIMPLE_IDENT.match(ident.name) and ident.name.upper() not in _KEYWORDS:
            ident.set("quoted", False)
    return tree.sql(DIALECT, pretty=True)


def _function_name(fn: exp.Func) -> str:
    if isinstance(fn, exp.Anonymous):
        return str(fn.name).lower()
    return fn.sql_name().lower()


def validate_sql(
    sql: str,
    allowed_schema: dict[str, dict[str, str]],
    max_rows: int,
) -> ValidatedQuery:
    sql = sql.strip().rstrip(";").strip()
    if not sql:
        raise ValidationError("empty SQL")

    try:
        statements = [s for s in sqlglot.parse(sql, dialect=DIALECT) if s is not None]
    except ParseError as e:
        raise ValidationError(f"SQL could not be parsed: {e}") from e

    if len(statements) != 1:
        raise ValidationError(f"exactly one statement is allowed, got {len(statements)}")
    tree = statements[0]

    if not isinstance(tree, exp.Query):
        raise ValidationError(f"only SELECT queries are allowed, got {tree.key.upper()}")

    for node in tree.walk():
        if isinstance(node, _FORBIDDEN_NODES):
            raise ValidationError(f"forbidden construct: {node.key.upper()}")
        if isinstance(node, exp.Select) and node.args.get("locks"):
            raise ValidationError("row locking clauses (FOR UPDATE/SHARE) are not allowed")
        if isinstance(node, exp.Func):
            name = _function_name(node)
            if name in _DENIED_FUNCTIONS or name.startswith(_DENIED_FUNCTION_PREFIXES):
                raise ValidationError(f"function not allowed: {name}")

    cte_names = {cte.alias_or_name.lower() for cte in tree.find_all(exp.CTE)}
    allowed_tables = {t.lower() for t in allowed_schema}
    used_tables: set[str] = set()
    for table in tree.find_all(exp.Table):
        if not isinstance(table.this, exp.Identifier):
            raise ValidationError("table functions are not allowed")
        if table.args.get("db") or table.args.get("catalog"):
            raise ValidationError(f"schema-qualified tables are not allowed: {table.sql(DIALECT)}")
        name = table.name.lower()
        if name in cte_names:
            continue
        if name not in allowed_tables:
            raise ValidationError(f"table not allowed or does not exist: {name}")
        used_tables.add(name)

    try:
        qualified = qualify(
            tree.copy(), schema=allowed_schema, dialect=DIALECT, validate_qualify_columns=True,
        )
    except OptimizeError as e:
        raise ValidationError(f"column check failed: {e}") from e

    qualified = _enforce_limit(qualified, max_rows)
    return ValidatedQuery(sql=qualified.sql(DIALECT), tables=sorted(used_tables), limit_applied=max_rows,
                          pretty=readable_sql(qualified))


def _enforce_limit(tree: exp.Query, max_rows: int) -> exp.Query:
    if isinstance(tree, exp.Select):
        limit = tree.args.get("limit")
        current = None
        if limit is not None:
            expr = limit.expression
            if isinstance(expr, exp.Literal) and expr.is_int:
                current = int(expr.this)
        if current is None or current > max_rows:
            tree = tree.limit(max_rows, copy=False)
        return tree
    # UNION / INTERSECT / EXCEPT: wrap so the cap applies to the whole result.
    return exp.select("*").from_(tree.subquery("q")).limit(max_rows)
