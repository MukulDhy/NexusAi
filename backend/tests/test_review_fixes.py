"""Regression tests for the second backend review pass."""

import uuid

from sqlalchemy import select

from tests.conftest import add_member, drain_jobs


def test_report_edited_after_send_request_cannot_be_approved(owner_with_org, new_user):
    owner = owner_with_org(demo=True)
    drain_jobs()
    admin = new_user("admin")
    add_member(owner, admin, "admin")
    rep = owner.post("/v1/reports", 201, json={"kind": "custom", "prompt": "Revenue and refund policy overview"}).json()
    drain_jobs()
    sent = owner.post(f"/v1/reports/{rep['id']}/send", 202, json={"recipients": ["cfo@example.com"]}).json()
    owner.patch(f"/v1/reports/{rep['id']}", json={"content_md": "# Different content than approved"})
    r = admin.post(f"/v1/approvals/{sent['approval_id']}", 409, json={"decision": "approve"})
    assert r.json()["code"] == "action_failed"
    assert admin.get("/v1/approvals?status=pending").json()  # still pending, nothing was sent


def test_report_send_unchanged_still_works(owner_with_org, new_user):
    owner = owner_with_org(demo=True)
    drain_jobs()
    admin = new_user("admin")
    add_member(owner, admin, "admin")
    rep = owner.post("/v1/reports", 201, json={"kind": "custom", "prompt": "Revenue and refund policy overview"}).json()
    drain_jobs()
    sent = owner.post(f"/v1/reports/{rep['id']}/send", 202, json={"recipients": ["cfo@example.com"]}).json()
    assert admin.post(f"/v1/approvals/{sent['approval_id']}", json={"decision": "approve"}).json()["status"] == "approved"


def test_eval_runs_are_scoped_to_their_workspace(owner_with_org):
    from app.db import session_scope
    from app.models import EvalRun

    a, b = owner_with_org(), owner_with_org()
    with session_scope() as db:
        ea = EvalRun(org_id=uuid.UUID(a.org["id"]), suite="policy", dataset_version="t", summary={"x": 1}, results=[])
        db.add(ea)
        db.flush()
        ea_id = str(ea.id)
    assert [e["id"] for e in a.get("/v1/admin/evals").json()] == [ea_id]
    assert b.get("/v1/admin/evals").json() == []
    b.get(f"/v1/admin/evals/{ea_id}", 404)
    a.get(f"/v1/admin/evals/{ea_id}", 200)


def test_login_is_rate_limited_per_ip(app, new_user, monkeypatch):
    from app.config import get_settings
    from app.api import deps

    monkeypatch.setattr(get_settings(), "auth_rate_limit_per_minute", 3)
    deps._rl.clear()
    u = new_user("rl")
    codes = [u.post("/v1/auth/login", None, json={"email": u.email, "password": "wrong-password-1"}).status_code
             for _ in range(5)]
    assert codes[:3] == [401, 401, 401] and codes[3:] == [429, 429]
    deps._rl.clear()


def test_connection_reports_no_password_when_none_given(owner_with_org):
    owner = owner_with_org(demo=True)
    conn = owner.get("/v1/connections").json()[0]
    assert conn["has_password"] is True
    from app.api.routers.connections import _has_password
    from app.models import Connection
    from app.security.crypto import encrypt_secret

    assert _has_password(Connection(secret_encrypted=encrypt_secret({"password": ""}))) is False
    assert _has_password(Connection(secret_encrypted=None)) is False


def test_openai_uses_max_completion_tokens_but_compat_servers_keep_max_tokens(monkeypatch):
    import httpx
    from app.ai.gateway import OpenAICompatProvider

    seen = []

    class FakeStream:
        status_code = 200

        def __enter__(self): return self
        def __exit__(self, *a): return False
        def iter_lines(self): return iter(["data: [DONE]"])

    class FakeClient:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def stream(self, method, url, json, headers):
            seen.append(json)
            return FakeStream()

    monkeypatch.setattr(httpx, "Client", FakeClient)
    for name, url in (("openai", "https://api.openai.com/v1"), ("compat", "http://localhost:11434/v1"),
                      ("openrouter", "https://openrouter.ai/api/v1")):
        OpenAICompatProvider(name, url, "k", 5).complete("m", "s", [], max_tokens=100, effort="low", json_mode=False,
                                                         on_text=None, cancel=None)
    assert "max_completion_tokens" in seen[0] and "max_tokens" not in seen[0]
    assert "max_tokens" in seen[1] and "max_completion_tokens" not in seen[1]
    assert "max_tokens" in seen[2]


def test_non_ascii_report_title_exports(owner_with_org):
    owner = owner_with_org(demo=True)
    drain_jobs()
    rep = owner.post("/v1/reports", 201, json={"title": "Отчёт 报告", "kind": "custom", "prompt": "Revenue overview please"}).json()
    drain_jobs()
    r = owner.get(f"/v1/reports/{rep['id']}/export?format=md", 200)
    assert "filename=" in r.headers["content-disposition"]


def test_jobs_of_other_members_are_not_readable(owner_with_org, new_user):
    owner = owner_with_org(demo=True)
    analyst, viewer = new_user("analyst"), new_user("viewer")
    add_member(owner, analyst, "analyst")
    add_member(owner, viewer, "viewer")
    job = owner.post("/v1/reports", 201, json={"kind": "custom", "prompt": "Revenue overview please"}).json()["job_id"]
    analyst.get(f"/v1/jobs/{job}", 404)
    owner.get(f"/v1/jobs/{job}", 200)
    drain_jobs()
