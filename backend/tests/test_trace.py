"""Developer trace: what is recorded, who can see it, and that it never affects the answer."""

import json

from app.ai.trace import MAX_TEXT, Trace
from tests.conftest import add_member, drain_jobs
from tests.test_chat import _ask


def _conv(api):
    return api.post("/v1/conversations", 201, json={}).json()["id"]


def _merged(events):
    out = {}
    for e in events:
        if e["type"] == "trace":
            out.setdefault(e["entry"]["id"], {}).update(e["entry"])
    return list(out.values())


def test_trace_has_every_step_and_is_saved_with_the_answer(owner_with_org):
    api = owner_with_org(demo=True)
    done, events = _ask(api, _conv(api), "What is total revenue?")
    live = _merged(events)
    kinds = [e["kind"] for e in live]
    assert kinds[0] == "request" and kinds[-1] == "response" and {"ai", "sql", "step"} <= set(kinds)
    assert all(e["status"] == "ok" for e in live)
    plan = next(e for e in live if e["kind"] == "ai")
    assert plan["request"]["system"] and "What is total revenue?" in plan["request"]["messages"][-1]["content"] and plan["response"]["text"]
    sql = next(e for e in live if e["kind"] == "sql")
    assert "SUM" in sql["request"]["generated"] and "LIMIT" in sql["response"]["executed"].upper()
    assert sql["response"]["rows"] == done["payload"]["sql"][0]["rows"]
    assert api.get(f"/v1/messages/{done['message_id']}/trace").json()["entries"] == live


def test_failed_query_and_retry_are_both_recorded(owner_with_org):
    api = owner_with_org(demo=True)
    _, events = _ask(api, _conv(api), "broken numbers")
    first, second = [e for e in _merged(events) if e["kind"] == "sql"]
    # The safety check knows the schema, so a bad column never reaches the database.
    assert first["status"] == "blocked" and "no_such_column" in first["response"]["error"] and not first["response"]["sent_to_database"]
    assert second["status"] == "ok" and "attempt 2" in second["title"]


def test_document_search_is_recorded(owner_with_org):
    api = owner_with_org(demo=True)
    drain_jobs()
    _, events = _ask(api, _conv(api), "What is the refund policy for electronics?")
    search = next(e for e in _merged(events) if e["kind"] == "docs")
    assert search["request"]["query"] and search["response"]["passages"][0]["document"]


def test_only_people_who_configure_ai_get_a_trace_and_only_for_their_own_answers(owner_with_org, new_user):
    owner = owner_with_org(demo=True)
    analyst, admin = new_user("analyst"), new_user("admin")
    add_member(owner, analyst, "analyst")
    add_member(owner, admin, "admin")
    done, events = _ask(analyst, _conv(analyst), "What is total revenue?")
    assert not _merged(events)
    analyst.get(f"/v1/messages/{done['message_id']}/trace", 403)
    mine, _ = _ask(owner, _conv(owner), "What is total revenue?")
    admin.get(f"/v1/messages/{mine['message_id']}/trace", 404)
    owner_with_org().get(f"/v1/messages/{mine['message_id']}/trace", 404)


def test_switching_the_feature_off_stops_recording(owner_with_org):
    api = owner_with_org(demo=True)
    api.req("PUT", "/v1/features/workspace", 200, json={"features": {"developer_panel": False}})
    done, events = _ask(api, _conv(api), "What is total revenue?")
    assert done["payload"]["status"] == "ok" and not _merged(events)
    api.get(f"/v1/messages/{done['message_id']}/trace", 403)


def test_untraced_answers_show_what_was_saved(owner_with_org):
    api = owner_with_org(demo=True)
    done, _ = _ask(api, _conv(api), "What is total revenue?")
    from sqlalchemy import null, update

    from app.db import session_scope
    from app.models import Message
    with session_scope() as db:
        db.execute(update(Message).where(Message.id == done["message_id"]).values(trace=null()))
    r = api.get(f"/v1/messages/{done['message_id']}/trace").json()
    assert r["partial"] and {"step", "ai", "sql"} <= {e["kind"] for e in r["entries"]}
    assert next(e for e in r["entries"] if e["kind"] == "sql")["response"]["rows"]


def test_giving_up_gets_a_second_look(owner_with_org, fake_llm, monkeypatch):
    provider = fake_llm.providers["fake"]
    real = provider._respond

    def shy(system, user, messages):  # says "cannot answer" once, like small models do
        if "single PostgreSQL SELECT" in system and "Look again" not in user:
            return json.dumps({"answerable": False, "reason": "no such column"})
        return real(system, user, messages)
    monkeypatch.setattr(provider, "_respond", shy)
    api = owner_with_org(demo=True)
    done, events = _ask(api, _conv(api), "What is total revenue?")
    assert done["payload"]["sql"][0]["status"] == "ok"
    assert any("look again" in e["title"] for e in _merged(events))


def test_tables_named_in_the_question_are_always_shown_to_the_model():
    from app.ai.sql_agent import select_tables

    def table(name, *cols, fks=()):
        return {"schema": "s", "name": name, "columns": [{"name": c} for c in cols], "foreign_keys": [
            {"columns": [f + "_id"], "ref_schema": "s", "ref_table": f, "ref_columns": ["id"]} for f in fks]}
    noise = [table(f"total_sales_region_{i}", "total", "sales", "region", "name") for i in range(40)]
    real = [table("regions", "id", "name"), table("cities", "id", fks=["regions"]), table("customers", "id", fks=["cities"]),
            table("orders", "id", fks=["customers"]), table("products", "id", "name")]
    got = {t["name"] for t in select_tables("total sales of products by region through customers and orders", noise + real, [])}
    assert {"regions", "customers", "orders", "products", "cities"} <= got and len(got) <= 40


def test_values_are_bounded_and_storable():
    t = Trace(lambda e: json.dumps(e))
    i = t.start("ai", "x", {"a": "y" * (MAX_TEXT + 5), "nul": "a\x00b", "other": {1, 2}})
    assert t.snapshot()[0]["status"] == "cancelled"  # never left running in a saved trace
    t.end(i)
    req = t.snapshot()[0]["request"]
    assert len(req["a"]) < MAX_TEXT + 60 and req["nul"] == "ab" and req["other"] == [1, 2]
    for _ in range(100):
        t.add("step", "big", response="z" * MAX_TEXT)
    assert "size limit" in t.snapshot()[-1]["response"]
    off = Trace()
    off.end(off.start("ai", "x"))
    assert off.snapshot() == []
