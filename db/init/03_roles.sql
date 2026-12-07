-- Least-privilege role used by the API. Even if every application-level check
-- failed, this role can only read the allowed tables and non-PII columns.
-- (Demo password: change it for anything beyond local use.)
CREATE ROLE querymind_ro LOGIN PASSWORD 'querymind_ro_pw' CONNECTION LIMIT 20;

REVOKE ALL ON SCHEMA public FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM PUBLIC;
GRANT CONNECT ON DATABASE shop TO querymind_ro;
GRANT USAGE ON SCHEMA public TO querymind_ro;

GRANT SELECT ON products, orders, order_items TO querymind_ro;
-- Column-level grant: email and phone are not readable at all.
GRANT SELECT (id, name, country, city, signup_date) ON customers TO querymind_ro;
-- No grant at all on admin_users.

ALTER ROLE querymind_ro SET default_transaction_read_only = on;
ALTER ROLE querymind_ro SET statement_timeout = '5s';
ALTER ROLE querymind_ro SET idle_in_transaction_session_timeout = '10s';
