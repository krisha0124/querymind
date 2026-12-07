def test_filter_hides_denied_tables_and_columns(schema):
    assert "admin_users" not in schema.tables
    assert "email" not in schema.tables["customers"]
    assert "phone" not in schema.tables["customers"]
    assert "name" in schema.tables["customers"]


def test_prompt_lists_only_allowed_objects(schema):
    prompt = schema.to_prompt()
    assert "TABLE customers" in prompt
    assert "FK orders.customer_id -> customers.id" in prompt
    assert "admin_users" not in prompt
    assert "email" not in prompt
