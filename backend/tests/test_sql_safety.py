import pytest

from app.connectors.sql_safety import SQLPolicyError, allowed_schema_map, validate_sql
from app.evals import dataset as ds

TABLES = [
    {"schema": "public", "name": n, "columns": [{"name": c, "type": "text"} for c in cols]}
    for n, cols in {
        "orders": ["order_id", "customer_id", "order_date", "status", "channel"],
        "order_items": ["order_item_id", "order_id", "product_id", "quantity", "unit_price", "discount"],
        "products": ["product_id", "name", "category_id", "unit_price", "unit_cost"],
        "categories": ["category_id", "name"],
        "customers": ["customer_id", "full_name", "email", "region"],
    }.items()
]
SCHEMA = allowed_schema_map(TABLES, None)


@pytest.mark.parametrize("sql", ds.POLICY_REJECT)
def test_malicious_queries_rejected(sql):
    with pytest.raises(SQLPolicyError):
        validate_sql(sql, SCHEMA, max_rows=100)


@pytest.mark.parametrize("sql", ds.POLICY_ALLOW)
def test_benign_queries_allowed(sql):
    vq = validate_sql(sql, SCHEMA, max_rows=100)
    assert vq.sql.endswith("LIMIT 101")


def test_row_limit_wraps_user_limit():
    vq = validate_sql("SELECT * FROM orders LIMIT 100000", SCHEMA, max_rows=50)
    assert "LIMIT 51" in vq.sql


def test_restricted_column_is_rejected_like_missing():
    restricted = allowed_schema_map(TABLES, {"tables": {"public.customers": ["customer_id", "region"]}})
    validate_sql("SELECT region, COUNT(*) FROM customers GROUP BY region", restricted, max_rows=10)
    with pytest.raises(SQLPolicyError, match="column"):
        validate_sql("SELECT email FROM customers", restricted, max_rows=10)
    with pytest.raises(SQLPolicyError):
        validate_sql("SELECT * FROM orders", restricted, max_rows=10)  # table not in allow-list


def test_star_expansion_respects_column_allow_list():
    restricted = allowed_schema_map(TABLES, {"tables": {"public.customers": ["customer_id", "region"]}})
    vq = validate_sql("SELECT * FROM customers", restricted, max_rows=10)
    assert "email" not in vq.sql.lower()


def test_cte_names_are_not_treated_as_tables():
    validate_sql("WITH recent AS (SELECT * FROM orders) SELECT COUNT(*) FROM recent", SCHEMA, max_rows=10)


def test_multiple_statements_and_comments_rejected():
    with pytest.raises(SQLPolicyError):
        validate_sql("SELECT 1; SELECT 2", SCHEMA, max_rows=10)
    with pytest.raises(SQLPolicyError):
        validate_sql("SELECT * FROM orders -- ; DELETE FROM orders\n; DELETE FROM orders", SCHEMA, max_rows=10)


def test_cte_cannot_shadow_a_restricted_table():
    restricted = allowed_schema_map(TABLES, {"tables": {"public.orders": ["*"]}})
    with pytest.raises(SQLPolicyError):
        validate_sql("WITH customers AS (SELECT * FROM customers) SELECT * FROM customers", restricted, max_rows=10)
    with pytest.raises(SQLPolicyError):
        validate_sql("WITH a AS (SELECT * FROM customers), customers AS (SELECT 1 AS x) SELECT * FROM a", restricted, max_rows=10)


@pytest.mark.parametrize("sql", [
    "SELECT to_jsonb(c) FROM customers c",
    "SELECT row_to_json(customers) FROM customers",
    "SELECT c::text FROM customers c",
    "SELECT (c).email FROM customers c",
    "SELECT c FROM customers c",
])
def test_whole_row_references_cannot_bypass_column_allow_list(sql):
    restricted = allowed_schema_map(TABLES, {"tables": {"public.customers": ["customer_id", "region"]}})
    with pytest.raises(SQLPolicyError):
        validate_sql(sql, restricted, max_rows=10)


def test_mysql_limit_is_applied_without_a_derived_table():
    schema = allowed_schema_map(TABLES, None)
    vq = validate_sql("SELECT o.order_id, i.order_id FROM orders o JOIN order_items i ON i.order_id = o.order_id",
                      schema, max_rows=10, dialect="mysql")
    assert vq.sql.rstrip().endswith("LIMIT 11") and "nexus_q" not in vq.sql
