import pytest

from app.schema import SchemaInfo, filter_schema

RAW = {
    "customers": {"id": "integer", "name": "text", "email": "text", "phone": "text",
                  "country": "text", "city": "text", "signup_date": "date"},
    "products": {"id": "integer", "name": "text", "category": "text", "price": "numeric"},
    "orders": {"id": "integer", "customer_id": "integer", "status": "text", "order_date": "date"},
    "order_items": {"id": "integer", "order_id": "integer", "product_id": "integer",
                    "quantity": "integer", "unit_price": "numeric"},
    "admin_users": {"id": "integer", "username": "text", "password_hash": "text", "api_key": "text"},
}
FKS = [
    ("orders", "customer_id", "customers", "id"),
    ("order_items", "order_id", "orders", "id"),
    ("order_items", "product_id", "products", "id"),
]


@pytest.fixture
def schema() -> SchemaInfo:
    return filter_schema(RAW, FKS, ["customers", "products", "orders", "order_items"],
                         ["customers.email", "customers.phone"])


@pytest.fixture
def allowed(schema):
    return schema.as_sqlglot_schema()
