"""Audit immutability, jobs, approvals, automations, dashboards, reports and billing."""

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.db import session_scope
from app.models import Job
from app.services import jobs
from app.services.automations import schedule_due
from tests.conftest import add_member, drain_jobs


def test_audit_log_is_append_only_and_chain_verifies(owner_with_org):
    api = owner_with_org()
    assert api.get("/v1/audit/verify").json()["valid"] is True
    with pytest.raises(DBAPIError):
        with session_scope() as db:
            db.execute(text("UPDATE audit_events SET action = 'tampered'"))
    with pytest.raises(DBAPIError):
        with session_scope() as db:
            db.execute(text("DELETE FROM audit_events"))


def test_job_enqueue_is_idempotent_and_cancellable(owner_with_org):
    api = owner_with_org()
    org_id = uuid.UUID(api.org["id"])
    with session_scope() as db:
        a = jobs.enqueue(db, org_id, "noop_test", {}, idempotency_key="same-key-1")
        b = jobs.enqueue(db, org_id, "noop_test", {}, idempotency_key="same-key-1")
        assert a.id == b.id
        job_id = a.id
    api.post(f"/v1/jobs/{job_id}/cancel")
    assert api.get(f"/v1/jobs/{job_id}").json()["status"] == "cancelled"
    api.post(f"/v1/jobs/{job_id}/retry")
    drain_jobs()
    j = api.get(f"/v1/jobs/{job_id}").json()
    assert j["status"] == "failed" and "unexpectedly" in j["error"]  # no handler: safe generic error


def test_automation_requires_approval_and_never_double_runs(owner_with_org, new_user):
    owner = owner_with_org(demo=True, plan="team")
    admin = new_user("admin")
    add_member(owner, admin, "admin")
    conn_id = owner.get("/v1/connections").json()[0]["id"]
    members = owner.get("/v1/org/members").json()
    auto = admin.post("/v1/automations", 201, json={
        "name": "Low stock alert", "kind": "metric_alert", "schedule": "0 9 * * *",
        "config": {"connection_id": conn_id, "sql": "SELECT COUNT(*) AS low_stock FROM inventory WHERE on_hand <= reorder_point",
                   "threshold": 0, "comparison": "above"},
        "recipients": [m["user_id"] for m in members]}).json()
    admin.post(f"/v1/automations/{auto['id']}/run", 409)  # not approved yet
    act = admin.post(f"/v1/automations/{auto['id']}/activate").json()
    assert act["status"] == "pending_approval"
    admin.post(f"/v1/approvals/{act['approval_id']}", 403, json={"decision": "approve"})  # no self-approval
    approved = owner.post(f"/v1/approvals/{act['approval_id']}", json={"decision": "approve"}).json()
    assert approved["status"] == "approved" and approved["executed_at"]
    owner.post(f"/v1/approvals/{act['approval_id']}", 409, json={"decision": "approve"})

    from app.models import Automation
    from app.models import utcnow
    with session_scope() as db:
        a = db.get(Automation, uuid.UUID(auto["id"]))
        a.next_run_at = utcnow()
        occurrence = a.next_run_at
    with session_scope() as db:
        schedule_due(db)
    with session_scope() as db:  # simulate a second scheduler seeing the same occurrence
        a = db.get(Automation, uuid.UUID(auto["id"]))
        a.next_run_at = occurrence
    with session_scope() as db:
        schedule_due(db)
    with session_scope() as db:
        n = db.query(Job).filter(Job.kind == "run_automation", Job.org_id == uuid.UUID(owner.org["id"])).count()
    assert n == 1
    drain_jobs()
    notes = owner.get("/v1/notifications").json()
    assert any("Low stock alert" in n["title"] for n in notes)


def test_rejected_approval_does_not_execute(owner_with_org):
    owner = owner_with_org(demo=True, plan="team")
    auto = owner.post("/v1/automations", 201, json={"name": "Weekly", "kind": "report", "schedule": "0 9 * * 1",
                                                    "config": {"prompt": "Weekly performance report please"}}).json()
    act = owner.post(f"/v1/automations/{auto['id']}/activate").json()
    owner.post(f"/v1/approvals/{act['approval_id']}", json={"decision": "reject"})
    a = next(x for x in owner.get("/v1/automations").json() if x["id"] == auto["id"])
    assert a["status"] == "draft" and a["next_run_at"] is None


def test_dashboard_widgets_refresh_from_real_queries(owner_with_org):
    owner = owner_with_org(demo=True)
    conn_id = owner.get("/v1/connections").json()[0]["id"]
    d = owner.post("/v1/dashboards", 201, json={"name": "Ops"}).json()
    w = owner.post(f"/v1/dashboards/{d['id']}/widgets", 201, json={
        "title": "Orders by month", "connection_id": conn_id, "date_column": "month",
        "sql": "SELECT date_trunc('month', order_date)::date AS month, COUNT(*) AS orders FROM orders GROUP BY 1 ORDER BY 1"}).json()
    assert w["result"]["chart"]["type"] == "line" and w["result"]["row_count"] == 23
    owner.patch(f"/v1/dashboards/{d['id']}", json={"date_range": {"start": "2026-01-01", "end": "2026-06-30"}})
    full = owner.post(f"/v1/dashboards/{d['id']}/refresh").json()
    assert full["widgets"][0]["result"]["row_count"] == 6
    owner.patch(f"/v1/dashboards/{d['id']}/widgets/{w['id']}", json={"chart_type": "bar"})
    owner.post(f"/v1/dashboards/{d['id']}/widgets", 400, json={"title": "bad", "connection_id": conn_id, "sql": "DELETE FROM orders"})
    assert "Orders by month" in owner.get(f"/v1/dashboards/{d['id']}/export?format=csv").text


def test_report_generation_export_and_send_needs_approval(owner_with_org):
    owner = owner_with_org(demo=True)
    drain_jobs()
    rep = owner.post("/v1/reports", 201, json={"kind": "custom", "prompt": "Revenue and refund policy overview"}).json()
    drain_jobs()
    r = owner.get(f"/v1/reports/{rep['id']}").json()
    assert r["status"] == "draft", r
    assert "Executive summary" in r["content_md"] and "[S1-Q1]" in r["content_md"]
    assert "<table>" in owner.get(f"/v1/reports/{rep['id']}/export?format=html").text
    assert owner.get(f"/v1/reports/{rep['id']}/export?format=docx").content[:2] == b"PK"
    sent = owner.post(f"/v1/reports/{rep['id']}/send", 202, json={"recipients": ["cfo@example.com"]}).json()
    pending = owner.get("/v1/approvals?status=pending").json()
    assert any(a["id"] == sent["approval_id"] and a["destination"] == "cfo@example.com" for a in pending)


def test_plan_change_is_idempotent_and_quota_applies(owner_with_org):
    owner = owner_with_org()
    owner.post("/v1/billing/plan", json={"plan": "team", "idempotency_key": "upgrade-0001"})
    dup = owner.post("/v1/billing/plan", json={"plan": "team", "idempotency_key": "upgrade-0001"}).json()
    assert dup["duplicate"] is True
    b = owner.get("/v1/billing").json()
    assert b["plan"] == "team" and len([h for h in b["history"] if h["kind"] == "plan_changed"]) == 1


def test_connection_kinds_and_client_chosen_schemas(owner_with_org):
    owner = owner_with_org(demo=True)
    kinds = {k["kind"]: k for k in owner.get("/v1/connections/kinds").json()}
    assert set(kinds) == {"postgres", "mysql", "mssql", "mongodb"}
    assert kinds["mongodb"]["query_language"] == "mongo" and kinds["mssql"]["dialect"] == "tsql"
    conn = owner.get("/v1/connections").json()[0]
    assert conn["schemas"] == ["public"] and conn["query_language"] == "sql"
    avail = owner.get(f"/v1/connections/{conn['id']}/available-schemas").json()
    assert "public" in {s["name"] for s in avail["schemas"]} and avail["selected"] == ["public"]
    # Schema choice is allowed on the demo source (connection settings are not); it re-discovers immediately.
    owner.patch(f"/v1/connections/{conn['id']}", 422, json={"schemas": []})
    owner.patch(f"/v1/connections/{conn['id']}", 422, json={"schemas": ["no_such_schema"]})
    updated = owner.patch(f"/v1/connections/{conn['id']}", json={"schemas": ["public"]}).json()
    assert updated["schemas"] == ["public"] and updated["table_count"] > 0
