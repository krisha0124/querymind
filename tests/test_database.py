"""Integration tests against a real Postgres loaded from db/init.

Skipped unless QUERYMIND_TEST_DATABASE_URL points at the read-only role
(CI sets it; locally: `docker compose up -d db`).
"""
import os

import psycopg
import pytest

from app.executor import ExecutionError, execute_readonly
from app.safety.validator import validate_sql
from app.schema import load_schema

RO_URL = os.environ.get("QUERYMIND_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not RO_URL, reason="QUERYMIND_TEST_DATABASE_URL not set")

ALLOWED = ["customers", "products", "orders", "order_items"]
DENIED = ["customers.email", "customers.phone"]


def test_live_schema_is_filtered():
    s = load_schema(RO_URL, ALLOWED, DENIED)
    assert set(s.tables) == set(ALLOWED)
    assert "email" not in s.tables["customers"]
    assert ("orders", "customer_id", "customers", "id") in s.foreign_keys


def test_validated_query_runs():
    s = load_schema(RO_URL, ALLOWED, DENIED)
    q = validate_sql("SELECT * FROM customers", s.as_sqlglot_schema(), max_rows=10)
    r = execute_readonly(RO_URL, q.sql, max_rows=10, timeout_ms=2000)
    assert len(r.rows) == 10 and "email" not in r.columns


def test_role_cannot_write_even_without_validator():
    with pytest.raises(ExecutionError):
        execute_readonly(RO_URL, "DELETE FROM orders", max_rows=10, timeout_ms=2000)
    with pytest.raises(ExecutionError):
        execute_readonly(RO_URL, "CREATE TABLE x (id int)", max_rows=10, timeout_ms=2000)


def test_role_cannot_read_restricted_data_even_without_validator():
    with pytest.raises(ExecutionError):
        execute_readonly(RO_URL, "SELECT * FROM admin_users", max_rows=10, timeout_ms=2000)
    with pytest.raises(ExecutionError):
        execute_readonly(RO_URL, "SELECT email FROM customers", max_rows=10, timeout_ms=2000)


def test_statement_timeout_enforced():
    with pytest.raises(ExecutionError, match="timeout"):
        execute_readonly(RO_URL, "SELECT pg_sleep(2)", max_rows=1, timeout_ms=200)


def test_row_cap_reports_truncation():
    r = execute_readonly(RO_URL, "SELECT id FROM orders", max_rows=5, timeout_ms=2000)
    assert len(r.rows) == 5 and r.truncated


def test_seed_data_present():
    admin = os.environ.get("QUERYMIND_TEST_ADMIN_URL")
    if not admin:
        pytest.skip("admin URL not set")
    with psycopg.connect(admin) as conn, conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM customers")
        assert cur.fetchone()[0] == 500
        cur.execute("SELECT COUNT(*) FROM orders")
        assert cur.fetchone()[0] == 4000
