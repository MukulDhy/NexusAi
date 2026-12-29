"""Checks on model-written queries: ignored statuses, wrong grouping, a lost last day and untrue statements.

The same shop is described in the terms of each database, so every rule is tested for all of them."""

import json
import uuid

import pytest

from app.ai import query_check as qc
from app.ai.gateway import RunContext
from app.ai.sql_agent import run_sql_task
from app.connectors.mongo_safety import validate_mongo
from app.connectors.sql_safety import SQLPolicyError, allowed_schema_map, validate_sql
from app.db import session_scope
from app.models import Connection
from tests.fakes import RuleProvider

SCHEMAS = {"postgres": "public", "mysql": "shop", "tsql": "dbo"}
TIMESTAMP = {"postgres": "timestamp with time zone", "mysql": "datetime", "tsql": "datetime2"}


def _table(schema, name, columns, pk=None, fks=()):
    return {"schema": schema, "name": name, "description": "", "primary_key": [pk] if pk else [], "row_estimate": 10,
            "columns": [{"name": c, "type": t} for c, t in columns.items()],
            "foreign_keys": [{"columns": [c], "ref_schema": schema, "ref_table": t, "ref_columns": [r]} for c, t, r in fks]}


def _shop(dialect):
    s, ts = SCHEMAS[dialect], TIMESTAMP[dialect]
    return [
        _table(s, "orders", {"id": "int", "status": "varchar", "ordered_at": ts, "order_day": "date", "shipping_state": "varchar"}, "id"),
        _table(s, "order_items", {"id": "int", "order_id": "int", "product_id": "int", "sku": "varchar", "quantity": "int",
                                  "line_total": "decimal"}, "id", [("order_id", "orders", "id"), ("product_id", "products", "id")]),
        _table(s, "products", {"id": "int", "name": "varchar", "status": "varchar"}, "id"),
    ]


def _checker(dialect, statuses=None, count=None):
    tables = _shop(dialect)
    s = SCHEMAS[dialect]
    statuses = statuses if statuses is not None else {(s, "orders", "status"): ["placed", "cancelled"],
                                                      (s, "products", "status"): ["active", "archived"]}
    return qc.QueryChecker(tables, allowed_schema_map(tables, None), statuses, mongo=False, dialect=dialect, count=count)


def _q(sql, dialect):
    """What the checker gets: the statement as the policy check rewrites it."""
    s = SCHEMAS[dialect]
    return validate_sql(sql, allowed_schema_map(_shop(dialect), None), max_rows=100, default_schema=s, dialect=dialect).original


every_sql = pytest.mark.parametrize("dialect", ["postgres", "mysql", "tsql"])


# ---------------------------------------------------------------- statuses


@every_sql
def test_ignored_order_status_is_found_joined_or_not(dialect):
    c, s = _checker(dialect), SCHEMAS[dialect]
    joined = "SELECT SUM(i.line_total) AS t FROM order_items i JOIN orders o ON o.id = i.order_id"
    order_status = [(s, "orders", "status")]
    assert c.ignored_statuses(c.facts(_q(joined, dialect))) == order_status
    assert c.ignored_statuses(c.facts(_q("SELECT SUM(line_total) AS t FROM order_items", dialect))) == order_status
    assert c.ignored_statuses(c.facts(_q("SELECT COUNT(*) AS n FROM orders", dialect))) == order_status
    assert c.ignored_statuses(c.facts(_q(joined + " WHERE o.status = 'placed'", dialect))) == []
    assert c.ignored_statuses(c.facts(_q("SELECT status, COUNT(*) AS n FROM orders GROUP BY status", dialect))) == []


@every_sql
def test_archived_products_still_have_sales(dialect):
    c, s = _checker(dialect), SCHEMAS[dialect]
    sold = """SELECT p.id, p.name, SUM(i.line_total) AS t FROM order_items i JOIN orders o ON o.id = i.order_id
              JOIN products p ON p.id = i.product_id WHERE o.status = 'placed' GROUP BY p.id, p.name"""
    assert c.ignored_statuses(c.facts(_q(sold, dialect))) == []
    assert c.ignored_statuses(c.facts(_q("SELECT COUNT(*) AS n FROM products", dialect))) == [(s, "products", "status")]


def test_status_columns_are_recognised_by_name_and_values():
    names = ["status", "orderStatus", "PaymentState", "shipping_state", "status_id", "is_deleted", "deletedAt", "statement", "estate", "payment.status"]
    table = _table("s", "t", dict.fromkeys(names, "text"))
    found = {c[2] for c in qc.status_columns([table], allowed_schema_map([table], None))}
    assert found == set(names) - {"statement", "estate"}
    assert qc._is_status("shipping_state", ["Kerala", "Goa"]) is False
    assert qc._is_status("state", ["draft", "done", "cancel"]) is True
    assert qc._is_status("status", [str(i) for i in range(31)]) is False
    assert qc._is_status("is_deleted", ["False"]) is False and qc._is_status("is_deleted", ["False", "True"]) is True


def test_columns_the_workspace_left_out_are_never_read():
    table = _table("s", "orders", {"id": "int", "status": "text"})
    assert qc.status_columns([table], allowed_schema_map([table], {"tables": {"s.orders": ["id"]}})) == []


def test_status_values_are_cached_and_failures_do_not_stop_the_question():
    calls = []
    good, bad = ("s", "a", "status"), ("s", "b", "status")

    def read(col):
        calls.append(col)
        if col == bad:
            raise qc.ConnectorError("timeout")
        return ["open", None, "x" * 100]

    source = uuid.uuid4().hex
    first = qc.load_status_values(source, [good, bad], read)
    assert first == {good: ["open", "x" * 40], bad: None} and qc.load_status_values(source, [good, bad], read) == first
    assert sorted(calls) == [good, bad]


@pytest.mark.parametrize("dialect,expected", [
    ("postgres", 'SELECT DISTINCT "status" FROM "public"."orders" LIMIT 31'), ("mysql", "SELECT DISTINCT `status` FROM `shop`.`orders` LIMIT 31"),
    ("tsql", "SELECT DISTINCT TOP 31 [status] FROM [dbo].[orders]")])
def test_values_query_passes_the_policy_check(dialect, expected):
    s = SCHEMAS[dialect]
    query = qc.values_query((s, "orders", "status"), "sql", dialect, 10)
    assert query == expected and _q(query, dialect)
    big = qc.values_query((s, "orders", "status"), "sql", dialect, 50_000_000)
    assert str(qc.SAMPLE_ROWS) in big and _q(big, dialect)


# ---------------------------------------------------------------- last day


@every_sql
@pytest.mark.parametrize("condition,expected", [
    ("ordered_at <= '2026-12-27'", "ordered_at < '2026-12-28'"),
    ("ordered_at BETWEEN '2026-01-01' AND '2026-12-31'", "ordered_at >= '2026-01-01' AND ordered_at < '2027-01-01'"),
    ("ordered_at <= '2026-12-27 00:00:00'", "ordered_at < '2026-12-28 00:00:00'"),
    ("'2026-12-27' >= ordered_at", "ordered_at < '2026-12-28'"),
])
def test_last_day_is_included(dialect, condition, expected):
    fixed = _checker(dialect).include_last_day(_q(f"SELECT COUNT(*) AS n FROM orders WHERE {condition}", dialect))
    assert qc.sql_facts(fixed, dialect).conditions == expected.split(" AND ")


@every_sql
@pytest.mark.parametrize("condition", ["ordered_at < '2026-12-28'", "ordered_at <= '2026-12-27 23:59:59'", "order_day <= '2026-12-27'",
                                       "CAST(ordered_at AS DATE) <= '2026-12-27'", "ordered_at >= '2026-12-27'"])
def test_correct_dates_are_left_alone(dialect, condition):
    assert _checker(dialect).include_last_day(_q(f"SELECT COUNT(*) AS n FROM orders WHERE {condition}", dialect)) is None


def test_today_stays_relative():
    fixed = _checker("postgres").include_last_day(_q("SELECT COUNT(*) AS n FROM orders WHERE ordered_at <= CURRENT_DATE", "postgres"))
    assert qc.sql_facts(fixed, "postgres").conditions == ["CAST(ordered_at AS DATE) <= CURRENT_DATE"]


# ---------------------------------------------------------------- grouping

BY_NAME = "SELECT p.name, SUM(i.line_total) AS t FROM order_items i JOIN products p ON p.id = i.product_id GROUP BY p.name"
BY_SKU = "SELECT p.id, p.name, i.sku, SUM(i.line_total) AS t FROM order_items i JOIN products p ON p.id = i.product_id GROUP BY p.id, p.name, i.sku"




@every_sql
def test_merged_names_and_split_products_are_reported(dialect):
    question = "Which product has the highest sales?"
    merged = _checker(dialect, count=lambda q: 2 if "g1" in q else 1).grouping_problems(_q(BY_NAME, dialect), question)
    assert len(merged) == 1 and "share the same name" in merged[0] and "Group by id" in merged[0]
    assert _checker(dialect, count=lambda q: 5).grouping_problems(_q(BY_NAME, dialect), question) == []  # names are unique

    split = _checker(dialect, count=lambda q: 9 if "sku" in q else 5)
    [problem] = split.grouping_problems(_q(BY_SKU, dialect), question)
    assert "grouping by sku" in problem
    assert split.grouping_problems(_q(BY_SKU, dialect), "Which product SKU has the highest sales?") == []  # it was asked for


@every_sql
def test_counting_queries_are_accepted_by_the_policy(dialect):
    seen = []

    def count(query):
        _q(query, dialect)
        seen.append(query)
        return 1

    cte = f"WITH big AS (SELECT id FROM orders WHERE status = 'placed') {BY_SKU.replace(' GROUP BY', ' WHERE i.order_id IN (SELECT id FROM big) GROUP BY')} ORDER BY t DESC"
    for sql in (BY_NAME, BY_SKU, cte):
        _checker(dialect, count=count).grouping_problems(_q(sql, dialect), "sales per product")
    assert len(seen) == 6


# ---------------------------------------------------------------- statements


@every_sql
def test_untrue_statements_are_removed_and_the_truth_is_added(dialect):
    c = _checker(dialect)
    sql = "SELECT SUM(i.line_total) AS t FROM order_items i JOIN orders o ON o.id = i.order_id WHERE i.sku = 'A1' AND o.ordered_at >= '2026-01-01'"
    true = ["Sales use line_total.", "Only SKU 'A1' is included.", "The period starts on 2026-01-01."]
    untrue = ["Only placed orders with a valid status are included.", "Only completed sales are considered (order_status = 'placed').",
              "Cancelled orders are excluded.", "Filtered by sku = 'B2'."]
    kept, conditions = c.describe(_q(sql, dialect), true + untrue)
    assert kept[:3] == true and len(kept) == 4
    assert "No filter on orders.status (values: 'cancelled', 'placed')" in kept[3]
    assert conditions == ["sku = 'A1'", "ordered_at >= '2026-01-01'"]


@every_sql
def test_true_statements_about_the_status_stay(dialect):
    said = ["Only placed orders are included (status = 'placed').", "Cancelled orders are excluded."]
    query = _q("SELECT COUNT(*) AS n FROM orders WHERE status = 'placed'", dialect)
    assert _checker(dialect).describe(query, said) == (said, ["status = 'placed'"])
    assert _checker(dialect).problems(query, "How many orders?", said) == []


# ---------------------------------------------------------------- MongoDB

M_TABLE = _table("shop", "orders", {"_id": "objectId", "status": "string", "payment.status": "string", "orderedAt": "date", "total": "number"}, "_id")
M_STATUSES = {("shop", "orders", "status"): ["placed", "cancelled"], ("shop", "orders", "payment.status"): ["paid", "failed"]}


def _mongo(pipeline):
    schema = allowed_schema_map([M_TABLE], None)
    query = json.dumps({"collection": "orders", "pipeline": pipeline})
    return (qc.QueryChecker([M_TABLE], schema, M_STATUSES, mongo=True, dialect=None),
            validate_mongo(query, schema, max_rows=100, default_schema="shop").original)


def test_mongo_statuses_and_statements():
    total = {"$group": {"_id": None, "t": {"$sum": "$total"}}}
    c, q = _mongo([total])
    assert c.ignored_statuses(c.facts(q)) == list(M_STATUSES)
    kept, conditions = c.describe(q, ["Only placed orders are counted.", "Sales are the sum of total."])
    assert kept[0] == "Sales are the sum of total." and "No filter on orders.status" in kept[1] and conditions == []
    c, q = _mongo([{"$match": {"status": "placed", "$expr": {"$eq": ["$payment.status", "paid"]}}}, total])
    assert c.problems(q, "total sales", ["Only placed orders are counted."]) == []


@pytest.mark.parametrize("match,expected", [
    ({"orderedAt": {"$gte": {"$date": "2026-01-01T00:00:00Z"}, "$lte": {"$date": "2026-12-27T00:00:00Z"}}},
     {"orderedAt": {"$gte": {"$date": "2026-01-01T00:00:00Z"}, "$lt": {"$date": "2026-12-28T00:00:00Z"}}}),
    ({"$expr": {"$lte": ["$orderedAt", {"$date": "2026-12-31T00:00:00.000Z"}]}}, {"$expr": {"$lt": ["$orderedAt", {"$date": "2027-01-01T00:00:00.000Z"}]}}),
    ({"orderedAt": {"$lte": {"$date": "2026-12-27T23:59:59Z"}}}, None),
    ({"total": {"$lte": 5}}, None),
])
def test_mongo_last_day(match, expected):
    c, q = _mongo([{"$match": match}])
    fixed = c.include_last_day(q)
    assert (json.loads(fixed)["pipeline"][0]["$match"] if fixed else None) == expected


def test_mongo_values_query_passes_the_policy_check():
    query = qc.values_query(("shop", "orders", "payment.status"), "mongo", None, 50_000_000)
    assert validate_mongo(query, allowed_schema_map([M_TABLE], None), max_rows=31, default_schema="shop")


# ---------------------------------------------------------------- the whole step, on the demo database


def _ask(api, fake_llm, monkeypatch, replies, question="Which product has the highest sales?"):
    """Run the query step with a model that gives these answers in turn. Returns (outcome, what the model was told)."""
    seen = []

    def respond(self, system, user, messages):
        seen.append((system, user))
        return json.dumps({"answerable": True, **replies[min(len(seen), len(replies)) - 1]})

    monkeypatch.setattr(RuleProvider, "_respond", respond)
    cid = uuid.UUID(api.get("/v1/connections").json()[0]["id"])
    with session_scope() as db:
        conn = db.get(Connection, cid)
        out = run_sql_task(db, fake_llm, RunContext(org_id=conn.org_id), conn, question, "Q1")
    return out, seen


LINES = "FROM order_items i JOIN orders o ON o.order_id = i.order_id JOIN products p ON p.product_id = i.product_id"


def test_the_model_sees_status_values_and_corrects_its_query(owner_with_org, fake_llm, monkeypatch):
    wrong = {"sql": f"SELECT p.name, SUM(i.quantity) AS units {LINES} GROUP BY p.name ORDER BY units DESC LIMIT 1",
             "assumptions": ["Only completed orders are included."]}
    right = {"sql": f"SELECT p.name, SUM(i.quantity) AS units {LINES} WHERE o.status = 'completed' GROUP BY p.product_id, p.name ORDER BY units DESC LIMIT 1",
             "assumptions": ["Only completed orders are included."]}
    out, seen = _ask(owner_with_org(demo=True), fake_llm, monkeypatch, [wrong, right])
    assert "values: 'cancelled', 'completed'" in seen[0][0]
    assert len(seen) == 2 and "orders.status (values:" in seen[1][1] and "has no such condition" in seen[1][1]
    assert out.status == "ok" and out.attempts == 1
    assert out.conditions == ["status = 'completed'"] and out.assumptions == ["Only completed orders are included."]


def test_a_model_that_insists_is_corrected_in_public(owner_with_org, fake_llm, monkeypatch):
    wrong = {"sql": f"SELECT SUM(i.quantity) AS units {LINES}", "assumptions": ["Only completed orders are included."]}
    out, seen = _ask(owner_with_org(demo=True), fake_llm, monkeypatch, [wrong], "How many units were sold?")
    assert len(seen) == 2 and out.status == "ok"  # asked once, not in a loop
    assert len(out.assumptions) == 1 and out.assumptions[0].startswith("No filter on orders.status")


def test_an_unusable_correction_keeps_the_first_query(owner_with_org, fake_llm, monkeypatch):
    first = {"sql": "SELECT COUNT(*) AS n FROM orders"}
    for second in ({"sql": "DELETE FROM orders"}, {"answerable": False, "reason": "no"}, {"sql": "SELECT nope FROM orders"}):
        out, _ = _ask(owner_with_org(demo=True), fake_llm, monkeypatch, [first, second], "How many orders?")
        assert out.status == "ok" and out.rows[0][0] > 0 and "COUNT(*)" in out.sql


def test_a_good_query_costs_no_extra_call(owner_with_org, fake_llm, monkeypatch):
    good = {"sql": "SELECT COUNT(*) AS n FROM orders WHERE status = 'completed'"}
    out, seen = _ask(owner_with_org(demo=True), fake_llm, monkeypatch, [good], "How many completed orders?")
    assert out.status == "ok" and len(seen) == 1


@every_sql
def test_first_and_last_date_need_no_status(dialect):
    query = _q("SELECT MIN(ordered_at) AS a, MAX(ordered_at) AS b FROM orders", dialect)
    assert _checker(dialect).problems(query, "How many years of data do you have?", []) == []


# ---------------------------------------------------------------- joins


def _chain(dialect, count=None):
    """Lines belong to shipments, shipments to orders; products have variants."""
    s = SCHEMAS[dialect]
    tables = [
        _table(s, "orders", {"id": "int", "status": "varchar"}, "id"),
        _table(s, "shipments", {"id": "int", "order_id": "int"}, "id", [("order_id", "orders", "id")]),
        _table(s, "products", {"id": "int", "name": "varchar", "status": "varchar"}, "id"),
        _table(s, "product_variants", {"id": "int", "product_id": "int", "label": "varchar"}, "id", [("product_id", "products", "id")]),
        _table(s, "lines", {"id": "int", "shipment_id": "int", "variant_id": "int", "quantity": "int", "line_total": "decimal"}, "id",
               [("shipment_id", "shipments", "id"), ("variant_id", "product_variants", "id")]),
        _table(s, "sales_view", {"order_id": "int", "product_id": "int", "quantity": "int"}),
    ]
    schema_map = allowed_schema_map(tables, None)
    statuses = {(s, "products", "status"): ["active", "archived"]}
    seen = []

    def counted(query):
        seen.append(validate_sql(query, schema_map, max_rows=1, default_schema=s, dialect=dialect))  # what the app would run
        return count

    checker = qc.QueryChecker(tables, schema_map, statuses, mongo=False, dialect=dialect, count=None if count is None else counted)
    return checker, seen, lambda q: validate_sql(q, schema_map, max_rows=100, default_schema=s, dialect=dialect).original


@every_sql
def test_a_join_on_the_wrong_id_is_refused(dialect):
    c, _, q = _chain(dialect)
    wrong = c.wrong_joins(q("SELECT SUM(l.quantity) AS u FROM lines l JOIN orders o ON l.shipment_id = o.id"))
    assert len(wrong) == 1 and "lines.shipment_id refers to shipments.id, not to orders.id" in wrong[0]
    assert c.wrong_joins(q("SELECT SUM(l.quantity) AS u FROM lines l JOIN shipments s ON l.shipment_id = s.id JOIN orders o ON s.order_id = o.id")) == []
    # A view declares no keys, so nothing can be said about it.
    assert c.wrong_joins(q("SELECT SUM(v.quantity) AS u FROM sales_view v JOIN shipments s ON s.order_id = v.order_id")) == []


@every_sql
def test_rows_repeated_by_a_join_are_reported(dialect):
    per_variant = """WITH a AS (SELECT p.id AS product_id FROM products p JOIN product_variants v ON v.product_id = p.id)
                     SELECT s.product_id, SUM(s.quantity) AS u FROM sales_view s JOIN a ON a.product_id = s.product_id GROUP BY s.product_id"""
    c, seen, q = _chain(dialect, count=3)
    assert "Double counting: a has several rows for one row of sales_view" in c.inflated_totals(q(per_variant))[0]
    assert len(seen) == 1  # the lookup itself passes the policy check
    assert c.describe(q(per_variant), [])[0][0].startswith("The total may be too high. Double counting")
    c, _, q = _chain(dialect, count=0)
    assert c.inflated_totals(q(per_variant)) == []  # one row each: nothing is repeated


@every_sql
def test_joins_that_repeat_nothing_need_no_lookup(dialect):
    c, seen, q = _chain(dialect, count=3)
    for sql in ("SELECT SUM(l.quantity) AS u FROM lines l JOIN shipments s ON l.shipment_id = s.id JOIN orders o ON s.order_id = o.id",
                "SELECT COUNT(DISTINCT o.id) AS n FROM orders o JOIN shipments s ON s.order_id = o.id"):
        assert c.inflated_totals(q(sql)) == [] and seen == []
    # Counted per variant, a product belongs to each of its variants.
    assert c.inflated_totals(q("SELECT v.label, COUNT(p.id) AS n FROM products p JOIN product_variants v ON v.product_id = p.id GROUP BY v.label")) == []


@every_sql
def test_variants_are_not_products_also_inside_a_subquery(dialect):
    c, _, q = _chain(dialect, count=0)
    sql = q("""WITH t AS (SELECT l.variant_id, SUM(l.line_total) AS s FROM lines l GROUP BY l.variant_id)
               SELECT v.label, t.s FROM t JOIN product_variants v ON v.id = t.variant_id""")
    assert "groups by product_variants.id" in c.grouping_problems(sql, "Which product had the highest sales?")[0]
    assert c.grouping_problems(sql, "Which product variant had the highest sales?") == []


@every_sql
def test_the_state_of_a_product_today_does_not_hide_its_sales(dialect):
    c, _, q = _chain(dialect)
    f = c.facts(q("""SELECT SUM(l.line_total) AS s FROM lines l JOIN product_variants v ON v.id = l.variant_id JOIN products p ON p.id = v.product_id
                     WHERE p.status = 'active'"""))
    assert [x[1:] for x in c.needless_statuses(f, "What are the total sales?")] == [("products", "status")]
    assert c.needless_statuses(f, "What are the total sales of active products?") == []
    assert c.needless_statuses(c.facts(q("SELECT COUNT(p.id) AS n FROM products p WHERE p.status = 'active'")), "How many products?") == []


@every_sql
@pytest.mark.parametrize("question,wrong", [("Which product had the highest sales?", True), ("Show revenue by product", True),
                                            ("How many units were sold?", False), ("Unit sales by product", False), ("Sales volume by product", False),
                                            ("Quantity per sales order", False)])
def test_sales_are_money_unless_units_are_meant(dialect, question, wrong):
    c, _, q = _chain(dialect)
    units = c.facts(q("SELECT variant_id, SUM(quantity) AS u FROM lines GROUP BY variant_id"))
    both = c.facts(q("SELECT variant_id, SUM(quantity) AS u, SUM(line_total) AS s FROM lines GROUP BY variant_id"))
    assert c.wrong_measure(units, question) is wrong and not c.wrong_measure(both, question)


# ---------------------------------------------------------------- the same for MongoDB


@pytest.mark.parametrize("pipeline,wrong", [
    ([{"$unwind": "$items"}, {"$group": {"_id": None, "s": {"$sum": "$total"}}}], True),
    ([{"$unwind": "$items"}, {"$group": {"_id": None, "s": {"$sum": "$items.total"}}}], False),
    ([{"$unwind": {"path": "$items"}}, {"$set": {"t": {"$multiply": ["$items.qty", "$items.price"]}}}, {"$group": {"_id": None, "s": {"$sum": "$t"}}}], False),
    ([{"$unwind": "$tags"}, {"$group": {"_id": "$tags", "s": {"$sum": "$total"}}}], False),  # per tag
    ([{"$lookup": {"from": "customers", "localField": "customerId", "foreignField": "_id", "as": "c"}}, {"$unwind": "$c"},
      {"$group": {"_id": "$c.city", "s": {"$sum": "$total"}}}], False),
    ([{"$lookup": {"from": "lines", "localField": "_id", "foreignField": "orderId", "as": "l"}}, {"$unwind": "$l"},
      {"$group": {"_id": "$status", "s": {"$sum": "$total"}}}], True)])
def test_mongo_unwind_repeats_the_document(pipeline, wrong):
    c = qc.QueryChecker([M_TABLE], {}, {}, mongo=True, dialect=None)
    assert bool(c.inflated_totals(json.dumps({"collection": "orders", "database": "shop", "pipeline": pipeline}))) is wrong


def test_mongo_collection_may_be_written_with_its_database():
    tables = [M_TABLE, _table("shop", "a.b", {"_id": "objectId"}, "_id"), _table("other", "logs", {"_id": "objectId"}, "_id")]
    permitted = allowed_schema_map(tables, None)

    def run(q):
        return validate_mongo(json.dumps(q), permitted, max_rows=5, default_schema="shop")

    assert run({"collection": "shop.orders", "pipeline": []}).tables == ["shop.orders"]
    assert run({"collection": "shop.orders", "database": "shop", "pipeline": []}).tables == ["shop.orders"]
    assert run({"collection": "other.logs", "pipeline": []}).tables == ["other.logs"]
    assert run({"collection": "a.b", "pipeline": []}).tables == ["shop.a.b"]
    joined = run({"collection": "orders", "pipeline": [{"$lookup": {"from": "shop.a.b", "localField": "x", "foreignField": "_id", "as": "y"}}]})
    assert json.loads(joined.original)["pipeline"][0]["$lookup"]["from"] == "a.b"
    for bad in ({"collection": "shop.secrets", "pipeline": []}, {"collection": "admin.users", "pipeline": []},
                {"collection": "other.logs", "database": "shop", "pipeline": []}):
        with pytest.raises(SQLPolicyError):
            run(bad)


# ---------------------------------------------------------------- end to end: a wrong total is never returned silently


def test_a_doubled_total_is_sent_back_to_the_model(owner_with_org, fake_llm, monkeypatch):
    doubled = "SELECT COUNT(o.order_id) AS orders FROM orders o JOIN order_items i ON i.order_id = o.order_id WHERE o.status = 'completed'"
    right = "SELECT COUNT(*) AS orders FROM orders WHERE status = 'completed'"
    api = owner_with_org(demo=True)
    out, calls = _ask(api, fake_llm, monkeypatch, [{"sql": doubled}, {"sql": right}], "How many orders are there?")
    assert out.status == "ok" and out.attempts == 2 and "Double counting: order_items" in calls[1][1]
    insisted, _ = _ask(api, fake_llm, monkeypatch, [{"sql": doubled}], "How many orders are there?")
    assert any(a.startswith("The total may be too high") for a in insisted.assumptions)
    assert float(insisted.rows[0][0]) > float(out.rows[0][0])


def test_a_wrong_join_never_returns_a_number(owner_with_org, fake_llm, monkeypatch):
    api = owner_with_org(demo=True)
    out, calls = _ask(api, fake_llm, monkeypatch, [{"sql": "SELECT SUM(i.quantity) AS s FROM order_items i JOIN orders o ON o.order_id = i.product_id"}],
                      "How many units were sold?")
    assert out.status == "error" and out.rows == [] and "refers to products.product_id" in calls[1][1]


@every_sql
def test_a_true_statement_about_another_status_column_is_no_false_alarm(dialect):
    """The products table has a plain "status" too, but the statement is about the order's."""
    s = SCHEMAS[dialect]
    tables = [_table(s, "products", {"id": "int", "status": "varchar"}, "id"),
              _table(s, "sales", {"product_id": "int", "order_status": "varchar", "fulfilment_status": "varchar", "total": "decimal"})]
    c = qc.QueryChecker(tables, allowed_schema_map(tables, None), {
        (s, "products", "status"): ["active", "archived"], (s, "sales", "order_status"): ["placed", "cancelled"],
        (s, "sales", "fulfilment_status"): ["shipped", "undelivered"]}, mongo=False, dialect=dialect)

    def facts(where):
        return c.facts(validate_sql(f"SELECT SUM(x.total) AS t FROM sales x JOIN products p ON p.id = x.product_id WHERE {where}",
                                    allowed_schema_map(tables, None), max_rows=5, default_schema=s, dialect=dialect).original)

    claim = "Only orders with 'placed' status and fulfilment status not in ('undelivered') are considered."
    assert c.false_claims([claim], facts("x.order_status = 'placed' AND x.fulfilment_status NOT IN ('undelivered')")) == []
    assert c.false_claims([claim], facts("x.order_status = 'placed'")) == [claim]


def test_a_name_that_starts_with_a_digit_is_explained():
    with pytest.raises(SQLPolicyError, match="rename 2026_sales"):
        _q("WITH a AS (SELECT id FROM orders), 2026_sales AS (SELECT id FROM orders) SELECT id FROM 2026_sales", "postgres")


# ---------------------------------------------------------------- a value looked for in the wrong column


@every_sql
def test_the_column_that_holds_a_value_is_found(dialect):
    s = SCHEMAS[dialect]
    tables = [_table(s, "products", {"id": "int", "title": "varchar", "category_id": "int", "notes": "text"}, "id", [("category_id", "categories", "id")]),
              _table(s, "categories", {"id": "int", "name": "varchar"}, "id")]
    permitted = allowed_schema_map(tables, None)
    c = qc.QueryChecker(tables, permitted, {}, mongo=False, dialect=dialect)
    asked = []

    def read(query):
        asked.append(validate_sql(query, permitted, max_rows=1, default_schema=s, dialect=dialect).sql)
        return "Audio" if "categories" in query else None

    def places(sql):
        return c.stored_elsewhere(validate_sql(sql, permitted, max_rows=5, default_schema=s, dialect=dialect).original, read)

    assert places("SELECT id FROM products WHERE title LIKE '%audio%'") == ["'audio' is stored as categories.name = 'Audio'"]
    assert len(asked) == 2  # only columns that hold names, and never the free text
    joined = "SELECT p.id FROM products p JOIN categories c ON c.id = p.category_id WHERE c.name = "
    assert places(joined + "'Audio'") == []  # already right: something else excludes the records
    assert places(joined + "'AUDIO'") == ["'AUDIO' is stored as categories.name = 'Audio'"]
    assert places("SELECT id FROM products WHERE id > 5") == []


def test_mongo_finds_the_field_that_holds_a_value():
    table = _table("shop", "products", {"_id": "objectId", "title": "string", "category": "string", "addedAt": "date"}, "_id")
    permitted = allowed_schema_map([table], None)
    c = qc.QueryChecker([table], permitted, {}, mongo=True, dialect=None)

    def read(query):
        validate_mongo(query, permitted, max_rows=1, default_schema="shop")
        return "Audio" if '"category"' in query else None

    query = {"collection": "products", "database": "shop", "pipeline": [
        {"$match": {"title": {"$regex": "audio", "$options": "i"}, "addedAt": {"$gte": {"$date": "2026-01-01T00:00:00Z"}}}}]}
    assert c.stored_elsewhere(json.dumps(query), read) == ["'audio' is stored as products.category = 'Audio'"]


def test_an_empty_answer_is_tried_again_in_the_right_column(owner_with_org, fake_llm, monkeypatch):
    api = owner_with_org(demo=True)
    first, _ = _ask(api, fake_llm, monkeypatch, [{"sql": "SELECT MIN(name) AS name FROM categories"}], "What is the first category?")
    value = first.rows[0][0]
    wrong = {"sql": f"SELECT product_id FROM products WHERE name = '{value.upper()}'"}
    right = {"sql": f"SELECT p.product_id FROM products p JOIN categories c ON c.category_id = p.category_id WHERE c.name = '{value}'"}
    out, calls = _ask(api, fake_llm, monkeypatch, [wrong, right], f"List the {value} products")
    assert out.rows and out.attempts == 2 and f"categories.name = '{value}'" in calls[1][1]
    # A model that does not manage to correct it: the empty result stands, not an error.
    out, _ = _ask(api, fake_llm, monkeypatch, [wrong, {"sql": "SELECT nothing FROM nowhere"}], f"List the {value} products")
    assert out.status == "ok" and out.rows == [] and "name" in out.sql
    assert out.disproves([f"Only records with name = '{value.upper()}'", "Only records with name = 'x'"]) == ["Only records with name = 'x'"]
    # A value that is nowhere: no second query.
    out, calls = _ask(api, fake_llm, monkeypatch, [{"sql": "SELECT product_id FROM products WHERE name = 'Flying carpet'"}], "List the flying carpets")
    assert out.status == "ok" and out.rows == [] and len(calls) == 1


# ---------------------------------------------------------------- a filter that filters nothing


@every_sql
def test_a_condition_inside_a_left_join_does_not_filter(dialect):
    c = _checker(dialect, count=lambda q: 0)
    sql = """SELECT p.id, SUM(i.quantity) AS u FROM products p LEFT JOIN order_items i ON i.product_id = p.id
             LEFT JOIN orders o ON o.id = i.order_id AND o.status = 'placed' {} GROUP BY p.id"""
    found = c.inflated_totals(_q(sql.format(""), dialect))
    assert len(found) == 1 and found[0].startswith("Filter without effect: status = 'placed'")
    assert c.inflated_totals(_q(sql.format("WHERE o.id IS NOT NULL"), dialect)) == []
    assert c.inflated_totals(_q(sql.format("").replace("LEFT JOIN orders", "JOIN orders"), dialect)) == []
    assert c.inflated_totals(_q(sql.format("").replace("SUM(i.quantity)", "SUM(CASE WHEN o.id IS NOT NULL THEN i.quantity END)"), dialect)) == []
    # Counting the filtered table itself is what such a join is for: products without orders show 0.
    lines = "SELECT p.id, COUNT(i.id) AS n FROM products p LEFT JOIN order_items i ON i.product_id = p.id AND i.quantity > 5 GROUP BY p.id"
    assert c.inflated_totals(_q(lines, dialect)) == []
