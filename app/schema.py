"""Live schema introspection.

The prompt is built from what is actually in the database (filtered by the
allow-lists), so the model is only ever shown tables and columns that exist and
that it is permitted to use.
"""
from dataclasses import dataclass, field

import psycopg

SCHEMA_QUERY = """
SELECT c.table_name, c.column_name, c.data_type
FROM information_schema.columns c
WHERE c.table_schema = 'public'
ORDER BY c.table_name, c.ordinal_position
"""

# information_schema hides constraints on tables the role does not own, so the
# read-only role reads foreign keys from pg_constraint instead.
FK_QUERY = """
SELECT cl.relname, a.attname, rcl.relname, ra.attname
FROM pg_constraint c
JOIN pg_class cl ON cl.oid = c.conrelid
JOIN pg_namespace n ON n.oid = cl.relnamespace
JOIN pg_class rcl ON rcl.oid = c.confrelid
JOIN LATERAL unnest(c.conkey, c.confkey) AS k(col, rcol) ON true
JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = k.col
JOIN pg_attribute ra ON ra.attrelid = c.confrelid AND ra.attnum = k.rcol
WHERE c.contype = 'f' AND n.nspname = 'public'
"""


@dataclass
class SchemaInfo:
    # table -> {column: type}
    tables: dict[str, dict[str, str]] = field(default_factory=dict)
    # (table, column, ref_table, ref_column)
    foreign_keys: list[tuple[str, str, str, str]] = field(default_factory=list)

    def as_sqlglot_schema(self) -> dict[str, dict[str, str]]:
        return {t: dict(cols) for t, cols in self.tables.items()}

    def to_prompt(self) -> str:
        lines = []
        for table, cols in sorted(self.tables.items()):
            col_str = ", ".join(f"{c} {t}" for c, t in cols.items())
            lines.append(f"TABLE {table} ({col_str})")
        for t, c, rt, rc in sorted(self.foreign_keys):
            lines.append(f"FK {t}.{c} -> {rt}.{rc}")
        return "\n".join(lines)


def filter_schema(
    raw: dict[str, dict[str, str]],
    fks: list[tuple[str, str, str, str]],
    allowed_tables: list[str],
    denied_columns: list[str],
) -> SchemaInfo:
    denied = {d.lower() for d in denied_columns}
    allowed = {t.lower() for t in allowed_tables}
    tables: dict[str, dict[str, str]] = {}
    for table, cols in raw.items():
        if table.lower() not in allowed:
            continue
        kept = {c: t for c, t in cols.items() if f"{table}.{c}".lower() not in denied}
        if kept:
            tables[table] = kept
    kept_fks = [
        fk for fk in fks
        if fk[0] in tables and fk[2] in tables
        and fk[1] in tables[fk[0]] and fk[3] in tables[fk[2]]
    ]
    return SchemaInfo(tables=tables, foreign_keys=kept_fks)


def load_schema(database_url: str, allowed_tables: list[str], denied_columns: list[str]) -> SchemaInfo:
    raw: dict[str, dict[str, str]] = {}
    with psycopg.connect(database_url) as conn, conn.cursor() as cur:
        cur.execute(SCHEMA_QUERY)
        for table, column, dtype in cur.fetchall():
            raw.setdefault(table, {})[column] = dtype
        cur.execute(FK_QUERY)
        fks = [tuple(r) for r in cur.fetchall()]
    return filter_schema(raw, fks, allowed_tables, denied_columns)
