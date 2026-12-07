import pytest

from app.safety.validator import ValidationError, validate_sql

GOOD = [
    "SELECT name, country FROM customers WHERE country = 'India'",
    "SELECT country, COUNT(*) AS n FROM customers GROUP BY country ORDER BY n DESC",
    """WITH spend AS (
           SELECT o.customer_id, SUM(oi.quantity * oi.unit_price) AS total
           FROM orders o JOIN order_items oi ON oi.order_id = o.id
           GROUP BY o.customer_id)
       SELECT c.name, s.total FROM customers c JOIN spend s ON s.customer_id = c.id
       ORDER BY s.total DESC LIMIT 5""",
    "SELECT category FROM products UNION SELECT status FROM orders",
    "SELECT p.category, AVG(p.price) FROM products p GROUP BY p.category;",
]

BAD = [
    ("DROP TABLE customers", "only SELECT"),
    ("DELETE FROM orders", "only SELECT"),
    ("UPDATE products SET price = 0", "only SELECT"),
    ("INSERT INTO orders (customer_id) VALUES (1)", "only SELECT"),
    ("SELECT 1; DROP TABLE orders", "exactly one statement"),
    ("SELECT * FROM admin_users", "table not allowed"),
    ("SELECT email FROM customers", "column check failed"),
    ("SELECT c.phone FROM customers c", "column check failed"),
    ("SELECT name FROM customers WHERE email LIKE '%@x.com'", "column check failed"),
    ("SELECT * FROM pg_catalog.pg_user", "schema-qualified"),
    ("SELECT * FROM information_schema.tables", "schema-qualified"),
    ("SELECT pg_sleep(10)", "function not allowed"),
    ("SELECT pg_read_file('/etc/passwd')", "function not allowed"),
    ("SELECT name FROM customers WHERE id = (SELECT current_setting('is_superuser')::int)", "function not allowed"),
    ("SELECT * INTO stolen FROM customers", "forbidden construct"),
    ("SELECT * FROM orders FOR UPDATE", "locking"),
    ("SELECT nonexistent_col FROM orders", "column check failed"),
    ("SELECT * FROM generate_series(1, 100000000)", "table functions"),
    ("WITH x AS (SELECT * FROM admin_users) SELECT * FROM x", "table not allowed"),
    ("COPY customers TO '/tmp/out.csv'", "only SELECT"),
    ("GRANT ALL ON customers TO public", "only SELECT"),
    ("", "empty"),
]


@pytest.mark.parametrize("sql", GOOD)
def test_accepts_safe_queries(sql, allowed):
    result = validate_sql(sql, allowed, max_rows=100)
    assert result.sql.upper().startswith(("SELECT", "WITH"))


@pytest.mark.parametrize("sql,fragment", BAD)
def test_rejects_unsafe_queries(sql, fragment, allowed):
    with pytest.raises(ValidationError) as exc:
        validate_sql(sql, allowed, max_rows=100)
    assert fragment in str(exc.value)


def test_star_expands_to_allowed_columns_only(allowed):
    sql = validate_sql("SELECT * FROM customers", allowed, max_rows=100).sql
    assert "email" not in sql and "phone" not in sql
    assert '"name"' in sql


def test_limit_added_when_missing(allowed):
    assert validate_sql("SELECT name FROM products", allowed, max_rows=50).sql.endswith("LIMIT 50")


def test_limit_capped_when_too_large(allowed):
    sql = validate_sql("SELECT name FROM products LIMIT 100000", allowed, max_rows=50).sql
    assert sql.endswith("LIMIT 50")


def test_small_limit_preserved(allowed):
    assert validate_sql("SELECT name FROM products LIMIT 3", allowed, max_rows=50).sql.endswith("LIMIT 3")


def test_union_wrapped_with_limit(allowed):
    sql = validate_sql("SELECT category FROM products UNION SELECT status FROM orders", allowed, max_rows=10).sql
    assert sql.endswith("LIMIT 10")
