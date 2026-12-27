"""Totals and time spans are calculated by the system, not by the model."""

import datetime as dt
from decimal import Decimal

from app.ai import arithmetic
from app.ai.gateway import RunContext
from app.ai.orchestrator import Orchestrator, Scope
from app.ai.sql_agent import SQLOutcome


def test_months_are_added_up_exactly():
    rows = [["2026-01-01", 308309.0, 81], ["2026-02-01", Decimal("319774.10"), 86], ["2026-03-01", None, 0]]
    assert arithmetic.sums(["month", "total_sales", "units_sold"], rows) == {"total_sales": "628083.10", "units_sold": "167"}


def test_numbers_that_cannot_be_added_are_left_out():
    rows = [[1, 2025, 4.5, 10.0, 99.0, 3, 7], [2, 2026, 4.7, 12.0, 98.0, 4, 8]]
    columns = ["product_id", "year", "avg_rating", "unit_price", "return_rate", "customers", "orders"]
    assert arithmetic.sums(columns, rows, 'SELECT COUNT(DISTINCT o."customer_id") AS "customers", COUNT(*) AS "orders"') == {"orders": "15"}
    assert arithmetic.sums(["region", "sales"], [["All", 5], ["North", 5]], "SELECT ... GROUP BY ROLLUP (region)") == {}
    assert arithmetic.sums(["sales"], [[5]]) == {} and arithmetic.sums(["name"], [["a"], ["b"]]) == {}


def test_time_between_two_dates():
    assert "is 1 year and 11 months, so nearly 2 years (calendar years with data: 2025, 2026)" in arithmetic.span([["2025-01-01T09:00:00+05:30", "2026-12-20"]])
    assert "is 1 year and 7 months (" in arithmetic.span([[dt.date(2025, 5, 5), dt.datetime(2026, 12, 27, 20)]])
    assert "is 12 days" in arithmetic.span([["2026-01-01", "2026-01-13"]])
    assert "is 5 years (calendar years with data: 2020 to 2025)" in arithmetic.span([["2020-01-01", "2025-01-01"]])
    assert arithmetic.span([["2026-01-01"]]) == "" and arithmetic.span([["2026-01-01", "a"], ["2026-01-02", "b"]]) == ""


def test_an_incomplete_result_has_no_total():
    rows = [["a", 1], ["b", 2]]
    assert arithmetic.notes(["name", "units"], rows) == "Calculated by the system: sum of units over these 2 rows = 3"
    assert arithmetic.notes(["name", "units"], rows, truncated=True) == ""


def test_the_model_is_given_the_total(fake_llm):
    o = Orchestrator(Scope(org_id=None, user_id=None, role="owner", connections=[]), RunContext(org_id=None), lambda e: None)
    o.sql = [SQLOutcome(id="Q1", question="q", connection_id="", connection_name="Shop", status="ok", columns=["month", "sales"],
                        rows=[["2026-01-01", 10.5], ["2026-02-01", 20.25]], row_count=2)]
    assert "sum of sales over these 2 rows = 30.75" in o._evidence_text()
    assert o._verify("Total ₹30.75 [Q1]")[1]["unsupported_numbers"] == []


def test_records_that_share_a_name_are_pointed_out():
    rows = [[2, "Zen Speaker", 7], [3, "Zen Speaker", 7], [1, "Nova", 12]]
    assert "'Zen Speaker' (product_id 2, 3)" in arithmetic.same_names(["product_id", "product_name", "units"], rows)
    assert "'Zen Speaker' (id 2, 3)" in arithmetic.same_names(["id", "name", "units"], rows)
    # One product in two months, and a vendor with two products, are nothing special.
    assert arithmetic.same_names(["product_id", "product_name", "units"], [[2, "Zen", 7], [2, "Zen", 9]]) == ""
    assert arithmetic.same_names(["product_id", "vendor_name"], [[2, "Acme"], [3, "Acme"]]) == ""
