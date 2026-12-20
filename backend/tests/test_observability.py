"""Monitoring, troubleshooting, audit and logs: scoping, redaction, request-id lookup, new endpoints."""

import json
import re
import logging
import uuid


from fastapi.testclient import TestClient
from sqlalchemy import text

from app.config import get_settings
from app.db import session_scope
from app.models import AuditEvent, Run, ToolCall
from app.observability import install_log_buffer, log_buffer
from app.services import jobs
from app.services.audit import audit
from app.services.metrics import normalise_reason
from tests.conftest import Api, add_member, drain_jobs


def make_platform_admin(api):
    with session_scope() as db:
        db.execute(text("UPDATE users SET is_platform_admin = true WHERE email = :e"), {"e": api.email})


def _ask(api, conv_id, text_):
    r = api.post(f"/v1/conversations/{conv_id}/messages", json={"content": text_})
    events = [json.loads(line[6:]) for line in r.text.splitlines() if line.startswith("data: ")]
    return next(e for e in events if e["type"] == "done"), next(e for e in events if e["type"] == "run"), r


# ------------------------------------------------------------------ redaction and logs


def test_log_buffer_redacts_secrets_and_emails():
    install_log_buffer()
    log = logging.getLogger("nexus.test")
    log.warning("login failed password=hunter2 for bob@example.com token=abc123 "
                "url=postgresql://user:s3cret@db/x mongodb+srv://u:pw@c/d Authorization: Bearer abcdefghijkl key sk-abcdefghijklmnopqrstuv")
    try:
        raise RuntimeError("boom api_key=XYZ999")
    except RuntimeError:
        log.exception("failed with secret=topsecret")
    blob = json.dumps(log_buffer.query(logger="nexus.test", limit=10))
    for leaked in ("hunter2", "bob@example.com", "abc123", "s3cret", "pw@", "abcdefghijkl", "sk-abcdefghijklmnopqrstuv", "XYZ999", "topsecret"):
        assert leaked not in blob, leaked
    assert "[REDACTED]" in blob and "[email]" in blob


def test_logs_endpoint_is_platform_admin_only_and_filters(owner_with_org):
    install_log_buffer()
    owner = owner_with_org()
    owner.get("/v1/platform/logs", 403)
    owner.get("/v1/platform/system", 403)
    owner.get("/v1/platform/lookup?q=abcdef", 403)
    logging.getLogger("nexus.test").error("distinct-marker-123 password=nope")
    make_platform_admin(owner)
    lines = owner.get("/v1/platform/logs?level=ERROR&q=distinct-marker-123").json()["lines"]
    assert lines and all(x["level"] == "ERROR" for x in lines) and "nope" not in json.dumps(lines)
    assert owner.get("/v1/platform/logs?level=ERROR&q=no-such-text-zzz").json()["lines"] == []


# ------------------------------------------------------------------ chat trace, request ids, bundle


def test_run_trace_request_id_lookup_and_debug_bundle(owner_with_org):
    api = owner_with_org(demo=True)
    drain_jobs()
    conv = api.post("/v1/conversations", 201, json={}).json()
    done, run_evt, resp = _ask(api, conv["id"], "show the broken metric")
    rid = resp.headers["X-Request-ID"]
    run_id = run_evt["run_id"]

    tr = api.get(f"/v1/admin/runs/{run_id}").json()
    assert tr["run"]["request_id"] == rid
    tools = [e for e in tr["events"] if e["kind"] == "tool"]
    models = [e for e in tr["events"] if e["kind"] == "model"]
    assert tools and models
    assert tools[0]["tool"] == "sql" and tools[0]["retries"] == 1 and tools[0]["query"]  # SQL text is shown
    offsets = [e["offset_ms"] for e in tr["events"]]
    assert offsets == sorted(offsets)
    assert tr["steps"] and tr["plan"]["id"] == "plan"
    assert any(a["action"] == "ai.query" for a in tr["related"]["audit"])

    # the lookup resolves the request id and also a run id
    for q in (rid, run_id):
        found = api.get(f"/v1/admin/lookup?q={q}").json()
        assert found["request_id"] == rid
        assert [r["id"] for r in found["runs"]] == [run_id]
        assert any(a["action"] == "ai.query" for a in found["audit"])
    assert api.get("/v1/admin/lookup?q=doesnotexist1234").json()["runs"] == []

    bundle = api.get(f"/v1/admin/runs/{run_id}/bundle").json()
    blob = json.dumps(bundle)
    assert bundle["schema"].startswith("nexusai.debug-bundle")
    assert api.email not in blob, [k for k in re.findall(r'.{60}' + re.escape(api.email) + '.{20}', blob)]
    assert "show the broken metric" not in blob  # no question text
    assert '"rows"' not in blob
    assert any(e.get("query") for e in bundle["events"])  # but the SQL is there for debugging

    runs = api.get("/v1/admin/runs?sort=slowest").json()
    assert runs[0]["request_id"] == rid
    assert api.get(f"/v1/admin/runs?q={rid}").json()[0]["id"] == run_id
    assert api.get("/v1/admin/runs?status=failed&q=" + rid).json() == []


def test_metrics_endpoints_shape_and_values(owner_with_org):
    api = owner_with_org(demo=True)
    drain_jobs()
    conv = api.post("/v1/conversations", 201, json={}).json()
    _ask(api, conv["id"], "What is our monthly revenue?")
    _ask(api, conv["id"], "What is our employee headcount?")

    ts = api.get("/v1/admin/metrics/timeseries?range=24h").json()
    assert ts["bucket"] == "hour" and sum(p["runs"] for p in ts["points"]) == 2
    assert {"p95_latency_ms", "cost_usd", "tokens_in", "tokens_out", "failed"} <= set(ts["points"][-1])
    assert api.get("/v1/admin/metrics/timeseries?range=30d").json()["bucket"] == "day"

    b = api.get("/v1/admin/metrics/breakdowns?range=7d").json()
    assert any(e["source"] == "tool" and e["code"] == "unanswerable" for e in b["errors"])
    assert {t["tool"] for t in b["latency"]["by_tool"]} >= {"sql"}
    assert b["latency"]["by_intent"] and b["cost"]["by_model"][0]["provider"] == "fake"
    assert b["cost"]["by_provider"][0]["calls"] >= 1 and b["cost"]["top_users"][0]["user"] == api.email
    assert len(b["slowest_runs"]) == 2 and len(b["expensive_runs"]) == 2

    ops = api.get("/v1/admin/metrics/operations").json()
    assert {"jobs", "connectors", "documents", "automations", "approvals", "quota", "auth"} <= set(ops)
    assert any(q["metric"] == "ai_requests" and q["used"] >= 2 and q["limit"] == 300 for q in ops["quota"])
    assert ops["connectors"] and ops["documents"]["indexed"] >= 1

    ov = api.get("/v1/admin/overview?range=24h").json()
    assert ov["runs"]["total"] == 2 and "queue" in ov and "top_errors" in ov and ov["runs"]["tokens_in"] > 0


def test_policy_rejections_aggregate_without_leaking_sql(owner_with_org):
    api = owner_with_org(demo=True)
    drain_jobs()
    org_id = uuid.UUID(api.org["id"])
    with session_scope() as db:
        run = Run(org_id=org_id, kind="chat", status="succeeded")
        db.add(run)
        db.flush()
        db.add(ToolCall(org_id=org_id, run_id=run.id, tool="sql", status="ok", duration_ms=5,
                        output={"sql": "SELECT 1", "policy_rejections": ["Table 'salaries' is not allowed.", "Table 'payroll' is not allowed.",
                                                                       "Only SELECT statements are allowed."]}))
    conns = api.get("/v1/connections").json()
    cid = next(c["id"] for c in conns)
    api.post(f"/v1/connections/{cid}/query", 400, json={"sql": "DELETE FROM orders"})
    pol = api.get("/v1/admin/metrics/breakdowns").json()["policy"]
    assert pol["ai_generated"] == 3 and pol["manual"] == 1 and pol["total"] == 4
    reasons = {r["reason"]: r["count"] for r in pol["by_reason"]}
    assert reasons["Table ? is not allowed."] == 2  # identifiers normalised away
    assert "DELETE" not in json.dumps(pol) and "salaries" not in json.dumps(pol)
    assert normalise_reason("Column \"x\" not allowed in 3 places") == "Column ? not allowed in ? places"


# ------------------------------------------------------------------ scoping / permissions


def test_other_workspace_sees_nothing_and_cannot_fetch_by_id(owner_with_org):
    a = owner_with_org(demo=True)
    drain_jobs()
    conv = a.post("/v1/conversations", 201, json={}).json()
    done, run_evt, resp = _ask(a, conv["id"], "What is our monthly revenue?")
    rid, run_id = resp.headers["X-Request-ID"], run_evt["run_id"]
    audit_id = a.get("/v1/audit?action=ai.query").json()["events"][0]["id"]
    cid = a.get("/v1/connections").json()[0]["id"]
    a.post(f"/v1/connections/{cid}/check")

    b = owner_with_org()
    assert b.get("/v1/admin/overview").json()["runs"]["total"] == 0
    assert sum(p["runs"] for p in b.get("/v1/admin/metrics/timeseries").json()["points"]) == 0
    br = b.get("/v1/admin/metrics/breakdowns").json()
    assert br["errors"] == [] and br["cost"]["by_model"] == [] and br["slowest_runs"] == []
    assert b.get("/v1/admin/metrics/operations").json()["connectors"] == []
    assert b.get("/v1/admin/runs").json() == []
    b.get(f"/v1/admin/runs/{run_id}", 404)
    b.get(f"/v1/admin/runs/{run_id}/bundle", 404)
    b.get(f"/v1/audit/{audit_id}", 404)
    b.get(f"/v1/admin/connections/{cid}/health-history", 404)
    for q in (rid, run_id):
        found = b.get(f"/v1/admin/lookup?q={q}").json()
        assert found["runs"] == [] and found["audit"] == [] and found["jobs"] == []
    assert b.get("/v1/audit/summary").json()["total"] <= 3  # only b's own events (org created etc.)


def test_viewer_and_analyst_cannot_use_admin_diagnostics(owner_with_org, new_user):
    owner = owner_with_org()
    analyst = new_user("analyst")
    add_member(owner, analyst, "analyst")
    for url in ("/v1/admin/metrics/timeseries", "/v1/admin/metrics/breakdowns", "/v1/admin/metrics/operations", "/v1/admin/health",
                "/v1/admin/lookup?q=abcdef", "/v1/audit/summary", "/v1/audit/status", "/v1/audit/facets"):
        analyst.get(url, 403)
    analyst.post("/v1/audit/verify", 403)


def test_audit_feature_switch_gates_new_audit_endpoints(owner_with_org):
    api = owner_with_org()
    api.req("PUT", "/v1/features/workspace", 200, json={"features": {"audit_log": False}})
    api.get("/v1/audit/summary", 403)
    api.get("/v1/audit/1", 403)
    ops = api.get("/v1/admin/metrics/operations").json()
    assert ops["auth"] is None  # audit-derived data is hidden too


# ------------------------------------------------------------------ jobs and connections


def test_job_detail_history_and_request_id(owner_with_org):
    api = owner_with_org()
    org_id = uuid.UUID(api.org["id"])
    with session_scope() as db:
        j = jobs.enqueue(db, org_id, "noop_test", {"secret_payload": "x"}, max_attempts=2)
        jid = str(j.id)
    drain_jobs()
    d = api.get(f"/v1/jobs/{jid}").json()
    assert d["status"] == "failed" and d["history"][-1]["outcome"] == "failed" and d["history"][-1]["attempt"] == 1
    assert "payload_keys" in d and "secret_payload" in d["payload_keys"] and "secret_payload" not in json.dumps(d["history"])
    api.post(f"/v1/jobs/{jid}/retry")
    drain_jobs()
    d = api.get(f"/v1/jobs/{jid}").json()
    assert any(h.get("event") == "manual_retry" for h in d["history"]) and len(d["history"]) >= 3
    ops = api.get("/v1/admin/metrics/operations").json()["jobs"]
    assert ops["failed"] >= 1 and ops["stale_locks"] == 0 and {"queued", "oldest_queued_age_s", "retried"} <= set(ops)
    assert api.get(f"/v1/jobs?request_id={d['request_id']}").json() if d["request_id"] else True


def test_stale_lock_is_reported(owner_with_org):
    api = owner_with_org()
    org_id = uuid.UUID(api.org["id"])
    with session_scope() as db:
        j = jobs.enqueue(db, org_id, "noop_test", {})
        db.execute(text("UPDATE jobs SET status='running', locked_at = now() - interval '1 hour' WHERE id = :i"), {"i": j.id})
        jid = str(j.id)
    assert api.get("/v1/admin/metrics/operations").json()["jobs"]["stale_locks"] == 1
    assert api.get(f"/v1/jobs/{jid}").json()["stale"] is True


def test_connection_health_history(owner_with_org):
    api = owner_with_org(demo=True)
    drain_jobs()
    cid = api.get("/v1/connections").json()[0]["id"]
    api.post(f"/v1/connections/{cid}/check")
    h = api.get(f"/v1/admin/connections/{cid}/health-history").json()
    assert h["checks"] and h["checks"][0]["ok"] is True and h["checks"][0]["latency_ms"] is not None
    conn = api.get("/v1/admin/metrics/operations").json()["connectors"][0]
    assert conn["last_latency_ms"] is not None and conn["failures_24h"] == 0 and conn["failing"] is False


# ------------------------------------------------------------------ health checks


def test_health_checks(owner_with_org, tmp_path, monkeypatch):
    api = owner_with_org()
    h = api.get("/v1/admin/health").json()
    by = {c["id"]: c for c in h["checks"]}
    assert by["database"]["status"] == "pass" and by["migrations"]["status"] == "pass"
    assert by["storage"]["status"] in ("pass", "warn") and by["features_file"]["status"] in ("pass", "warn")
    assert by["worker"]["status"] in ("warn", "pass")  # no worker runs under pytest
    assert all(c["message"] and c["status"] in ("pass", "warn", "fail") for c in h["checks"])
    assert "config" not in by and str(get_settings().storage_dir) not in json.dumps(h)  # platform-only detail
    # a broken features file is reported with a fix hint
    bad = tmp_path / "features.json"
    bad.write_text("{not json", encoding="utf-8")
    monkeypatch.setenv("NEXUS_FEATURES_FILE", str(bad))
    ff = {c["id"]: c for c in api.get("/v1/admin/health").json()["checks"]}["features_file"]
    assert ff["status"] == "fail" and ff["hint"]
    make_platform_admin(api)
    assert "config" in {c["id"]: c for c in api.get("/v1/admin/health").json()["checks"]}


# ------------------------------------------------------------------ audit log


def test_audit_filters_summary_detail_export_and_verification(owner_with_org, new_user):
    api = owner_with_org()
    member = new_user("analyst")
    add_member(api, member, "analyst")
    mid = next(m["id"] for m in api.get("/v1/org/members").json() if m["email"] == member.email)
    api.patch(f"/v1/org/members/{mid}", json={"role": "viewer"})

    ev = api.get("/v1/audit?action=member.role").json()["events"]
    assert len(ev) == 1 and ev[0]["sensitive"] is True
    assert api.get("/v1/audit?action=%25").json()["events"] == []  # LIKE wildcards are escaped
    assert api.get("/v1/audit?resource_type=membership").json()["events"]
    assert api.get("/v1/audit?q=" + member.email).json()["events"]  # free text matches details
    assert api.get("/v1/audit?sensitive=true").json()["events"]
    assert api.get("/v1/audit?outcome=denied").json()["events"] == []
    rid = ev[0]["request_id"]
    assert api.get(f"/v1/audit?request_id={rid}").json()["events"]

    d = api.get(f"/v1/audit/{ev[0]['id']}").json()
    assert d["diff"] == [{"field": "value", "before": "analyst", "after": "viewer"}] and d["hash"]
    fx = api.get("/v1/audit/facets").json()
    assert "membership" in fx["resource_types"] and "member.role_changed" in fx["actions"]

    s = api.get("/v1/audit/summary?days=7").json()
    assert s["total"] >= 3 and s["per_day"] and s["top_actors"][0]["actor"] == api.email
    assert any(x["action"] == "member.role_changed" for x in s["sensitive"]["by_action"]) and s["sensitive"]["recent"]

    assert api.get("/v1/audit/status").json()["last_verification"] is None
    v = api.post("/v1/audit/verify").json()
    assert v["valid"] is True and v["verified_at"]
    st = api.get("/v1/audit/status").json()
    assert st["last_verification"]["valid"] is True and st["events"] >= 3

    # exports: JSON and CSV, formulas neutralised, and the export itself is audited
    org_id = uuid.UUID(api.org["id"])
    with session_scope() as db:
        audit(db, "test.formula", org_id=org_id, actor_email="=HYPERLINK(\"http://x\")", details={"note": "+cmd"})
    csv_text = api.get("/v1/audit/export?action=test.formula").text
    assert "'=HYPERLINK" in csv_text and "\n=HYPERLINK" not in csv_text and ",=HYPERLINK" not in csv_text
    js = api.get("/v1/audit/export?action=test.formula&format=json").json()
    assert js[0]["action"] == "test.formula" and js[0]["hash"]
    assert api.get("/v1/audit?action=audit.exported").json()["events"]
    assert api.get("/v1/audit/verify").json()["valid"] is True


def test_auth_events_in_summary_are_scoped_to_members(owner_with_org, new_user):
    a = owner_with_org()
    b = owner_with_org()
    anon = TestClient(a.c.app)
    api = Api(anon)
    for _ in range(2):
        api.post("/v1/auth/login", 401, json={"email": a.email, "password": "wrong-password-1"})
    with session_scope() as db:
        assert db.query(AuditEvent).filter(AuditEvent.action == "auth.login", AuditEvent.outcome == "denied").count() >= 2
    sa = a.get("/v1/audit/summary").json()["auth"]
    sb = b.get("/v1/audit/summary").json()["auth"]
    assert sa["failed_logins"] == 2 and sb["failed_logins"] == 0
    for _ in range(8):  # reach the lockout threshold
        api.post("/v1/auth/login", None, json={"email": a.email, "password": "wrong-password-1"})
    sa = a.get("/v1/audit/summary").json()["auth"]
    assert sa["lockouts"] == 1 and sa["locked_attempts"] >= 1


# ------------------------------------------------------------------ platform + prometheus


def test_platform_system_and_lookup(owner_with_org):
    api = owner_with_org(demo=True)
    drain_jobs()
    conv = api.post("/v1/conversations", 201, json={}).json()
    _, run_evt, resp = _ask(api, conv["id"], "What is our monthly revenue?")
    rid = resp.headers["X-Request-ID"]
    make_platform_admin(api)
    s = api.get("/v1/platform/system").json()
    assert s["process"]["requests_total"] > 0 and s["db_pool"] and s["route_groups"]
    assert {"queued", "running", "stale_locks"} <= set(s["jobs"]) and s["health"]["checks"]
    assert any(g["group"].startswith("/v1/") and g["p95_ms"] is not None for g in s["route_groups"])
    f = api.get(f"/v1/platform/lookup?q={rid}").json()
    assert f["runs"] and f["runs"][0]["org"] == api.org["name"]
    assert "/v1/conversations/" not in json.dumps(s["route_groups"])  # templates, never raw ids/urls


def test_prometheus_endpoint_off_by_default_and_protected(owner_with_org, monkeypatch):
    api = owner_with_org()
    api.get("/metrics", 404)
    s = get_settings()
    monkeypatch.setattr(s, "metrics_enabled", True)
    monkeypatch.setattr(s, "metrics_token", "tok-123456")
    anon = Api(TestClient(api.c.app))
    anon.get("/metrics", 401)
    anon.get("/metrics", 401, headers={"Authorization": "Bearer wrong"})
    api.get("/metrics", 403)  # signed in, not a platform admin
    r = anon.get("/metrics", 200, headers={"Authorization": "Bearer tok-123456"})
    assert "nexus_uptime_seconds" in r.text and "nexus_http_requests_total" in r.text and "nexus_jobs" in r.text
    assert "tok-123456" not in r.text
    make_platform_admin(api)
    api.get("/metrics", 200)
