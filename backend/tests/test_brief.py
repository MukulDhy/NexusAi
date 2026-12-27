"""How a question is read before it is answered: default period, clarifying inputs, schema awareness."""

import datetime as dt
import json

from app.ai import brief as briefs
from app.ai import genui
from tests.conftest import add_member, drain_jobs
from tests.test_chat import _ask


def _conv(api):
    return api.post("/v1/conversations", 201, json={}).json()["id"]


def _spy(fake_llm, monkeypatch):
    """Record (system, last message) of every model call."""
    seen, provider = [], fake_llm.providers["fake"]
    real = provider._respond
    monkeypatch.setattr(provider, "_respond", lambda s, u, m: seen.append((s, u)) or real(s, u, m))
    return seen


def test_missing_period_becomes_this_year_to_date(owner_with_org, fake_llm, monkeypatch):
    from app.db import session_scope
    from app.services.chat import build_history

    seen = _spy(fake_llm, monkeypatch)
    api = owner_with_org(demo=True)
    api.patch("/v1/org", json={"suggestions_enabled": True})
    cid = _conv(api)
    done, events = _ask(api, cid, "give me the saler of year")
    today = dt.date.today()
    b = done["payload"]["brief"]
    assert b["period"] == {"mode": "default", "label": "This year to date", "start": f"{today.year}-01-01", "end": today.isoformat()}
    assert b["alternatives"] and b["sources"] == ["Demo e-commerce (synthetic)"]
    assert "current year to date" in done["payload"]["assumptions"][0]
    kinds = [e.get("kind") for e in events if e["type"] == "artifact"]
    assert kinds.index("brief") < kinds.index("sql")  # shown before the work starts
    [sql_prompt] = [u for s, u in seen if "single PostgreSQL SELECT" in s]
    assert f"Reporting period: {today.year}-01-01 to {today.isoformat()}" in sql_prompt
    assert done["payload"]["sql"][0]["question"] == "revenue"  # the instruction isn't shown to the user
    with session_scope() as db:
        assert "This year to date" in build_history(db, cid, None)[-1]["note"]


def test_a_query_without_the_dates_is_not_labelled_with_them(owner_with_org):
    api = owner_with_org(demo=True)
    done, _ = _ask(api, _conv(api), "unfiltered saler")
    p = done["payload"]
    assert p["brief"]["period"]["applied"] is False and "year to date (" not in " ".join(p["assumptions"])
    assert any("may cover all dates" in a for a in p["assumptions"])
    assert "Period" not in briefs.describe(p["brief"])
    period = {"start": "2026-01-01", "end": "2026-12-25"}
    assert briefs.mentions_period("WHERE d >= date_trunc('year', CURRENT_DATE)", period)
    assert briefs.mentions_period("WHERE YEAR(d) = 2026", period) and not briefs.mentions_period("SELECT SUM(x) FROM t", period)


def test_planner_sees_today_tables_metrics_and_only_permitted_columns_and_documents(owner_with_org, new_user, fake_llm, monkeypatch):
    owner = owner_with_org(demo=True)
    drain_jobs()
    conn = owner.get("/v1/connections").json()[0]
    owner.patch(f"/v1/connections/{conn['id']}", json={"allowed": {"tables": {"public.orders": ["order_id", "status"]}}})
    doc = owner.get("/v1/documents").json()["documents"][0]
    owner.patch(f"/v1/documents/{doc['id']}", json={"access_roles": []})
    analyst = new_user()
    add_member(owner, analyst, "analyst")
    seen = _spy(fake_llm, monkeypatch)
    _ask(analyst, _conv(analyst), "What is total revenue?")
    plan = next(u for s, u in seen if "planning component" in s)
    assert f"TODAY: {dt.date.today().isoformat()}" in plan and "Defined metrics:" in plan
    assert "public.orders(order_id, status)" in plan
    assert "public.customers" not in plan
    assert doc["title"] not in plan


def test_unclear_question_returns_inputs(owner_with_org):
    api = owner_with_org(demo=True)
    done, _ = _ask(api, _conv(api), "which report")
    p = done["payload"]
    assert p["status"] == "clarify" and p["brief"] is None
    [form] = p["ui"]
    assert [f["label"] for f in form["fields"]] == ["Region"]  # the unusable field was dropped


def test_listing_tables_needs_no_query(owner_with_org):
    api = owner_with_org(demo=True)
    done, _ = _ask(api, _conv(api), "list my tables")
    q = done["payload"]["sql"][0]
    assert q["status"] == "ok" and q["sql"] == "" and "public.orders" in [r[0] for r in q["rows"]]


def test_period_and_form_edge_cases():
    today = dt.date(2026, 12, 25)
    r = briefs.resolve_period
    assert r(briefs.Period(mode="none"), today) is None
    assert r(briefs.Period(mode="stated", start="2026-09-30", end="2026-07-01", label="Q3"), today)["start"] == "2026-07-01"
    assert r(briefs.Period(mode="stated", start="soon", end=None), today) is None
    f = genui.FormField
    assert f(label="a", kind="select").kind == "text" and f(label="a", kind="range", min=5, max=1).kind == "number"
    assert f(label="a", kind="range", min=1, max=5).kind == "range"
    assert genui.make_form("x", [{"kind": "text"}]) is None
    json.dumps(briefs.to_payload(briefs.Brief(goal="x"), today, []))


def test_free_plan_can_connect_several_databases(owner_with_org):
    from app.services.plans import PLANS

    assert PLANS["free"]["limits"]["connections"] >= 5
