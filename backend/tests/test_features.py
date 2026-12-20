"""Feature switches: defaults, workspace + platform layers, enforcement, permissions, audit, isolation."""

import pytest
from sqlalchemy import select, text

from app.db import session_scope
from app.models import AuditEvent, PlatformSetting
from tests.conftest import add_member


@pytest.fixture(autouse=True)
def clean_platform_overrides():
    yield
    with session_scope() as db:
        db.execute(text("DELETE FROM platform_settings"))


def make_platform_admin(api):
    with session_scope() as db:
        db.execute(text("UPDATE users SET is_platform_admin = true WHERE email = :e"), {"e": api.email})


def test_everything_on_by_default(owner_with_org):
    o = owner_with_org()
    body = o.get("/v1/features").json()
    assert body["can_manage"] is True
    assert all(f["enabled"] for f in body["features"])
    keys = {f["key"] for f in body["features"]}
    assert {"chat", "audit_log", "connector.mongodb", "demo_data", "exports"} <= keys
    org = o.get("/v1/org").json()
    assert org["features"]["chat"] is True and "features.manage" in org["permissions"]


def test_workspace_disable_blocks_endpoint(owner_with_org):
    o = owner_with_org()
    o.post("/v1/conversations", 201, json={})
    r = o.req("PUT", "/v1/features/workspace", 200, json={"features": {"chat": False}}).json()
    chat = next(f for f in r["features"] if f["key"] == "chat")
    assert chat["enabled"] is False and chat["disabled_by"] == "workspace"
    r = o.get("/v1/conversations", 403)
    assert r.json()["code"] == "feature_disabled"
    assert o.get("/v1/org").json()["features"]["chat"] is False
    o.get("/v1/dashboards", 200)  # others unaffected
    o.req("PUT", "/v1/features/workspace", 200, json={"features": {"chat": None}})
    o.get("/v1/conversations", 200)


def test_connector_kind_and_parent(owner_with_org):
    o = owner_with_org()
    o.req("PUT", "/v1/features/workspace", 200, json={"features": {"connector.mysql": False}})
    body = {"kind": "mysql", "config": {"host": "h", "port": 3306, "database": "d", "username": "u", "password": "p"}}
    r = o.post("/v1/connections/test", 403, json=body)
    assert r.json()["code"] == "feature_disabled"
    o.req("PUT", "/v1/features/workspace", 200, json={"features": {"data_connections": False}})
    feats = {f["key"]: f for f in o.get("/v1/features").json()["features"]}
    assert feats["connector.postgres"]["enabled"] is False and feats["connector.postgres"]["disabled_by"] == "workspace"


def test_platform_disable_overrides_workspace_enable(owner_with_org, new_user):
    o = owner_with_org()
    admin = new_user("padmin")
    make_platform_admin(admin)
    o.req("PUT", "/v1/features/workspace", 200, json={"features": {"reports": True}})
    admin.req("PUT", "/v1/platform/features", 200, json={"features": {"reports": False}})
    feats = {f["key"]: f for f in o.get("/v1/features").json()["features"]}
    assert feats["reports"]["enabled"] is False and feats["reports"]["disabled_by"] == "platform"
    assert o.get("/v1/reports", 403).json()["code"] == "feature_disabled"
    pf = {f["key"]: f for f in admin.get("/v1/platform/features").json()["features"]}
    assert pf["reports"]["overridden"] is True and pf["reports"]["file_default"] is True
    admin.req("PUT", "/v1/platform/features", 200, json={"features": {"reports": None}})
    o.get("/v1/reports", 200)


def test_demo_data_platform_switch(new_user):
    admin = new_user("padmin")
    make_platform_admin(admin)
    admin.req("PUT", "/v1/platform/features", 200, json={"features": {"demo_data": False}})
    u = new_user("demo")
    org = u.post("/v1/orgs", 201, json={"name": "No Demo Co", "with_demo_data": True}).json()
    assert org["id"]
    assert u.get("/v1/connections").json() == []


def test_permissions(owner_with_org, new_user):
    o = owner_with_org()
    analyst = new_user("analyst")
    add_member(o, analyst, "analyst")
    analyst.get("/v1/features", 200)  # any member can read
    analyst.req("PUT", "/v1/features/workspace", 403, json={"features": {"chat": False}})
    admin_member = new_user("adm")
    add_member(o, admin_member, "admin")
    admin_member.req("PUT", "/v1/features/workspace", 200, json={"features": {"exports": False}})
    # platform endpoints: platform admins only (a workspace owner is not one)
    o.get("/v1/platform/features", 403)
    o.req("PUT", "/v1/platform/features", 403, json={"features": {"chat": False}})


def test_unknown_key_422(owner_with_org, new_user):
    o = owner_with_org()
    assert o.req("PUT", "/v1/features/workspace", 422, json={"features": {"nope": False}})
    admin = new_user("padmin")
    make_platform_admin(admin)
    assert admin.req("PUT", "/v1/platform/features", 422, json={"features": {"nope": False}})
    assert o.req("PUT", "/v1/features/workspace", 422, json={"features": {"chat": "maybe"}})


def test_changes_are_audited(owner_with_org, new_user):
    o = owner_with_org()
    o.req("PUT", "/v1/features/workspace", 200, json={"features": {"billing": False}})
    with session_scope() as db:
        ev = db.scalars(select(AuditEvent).where(AuditEvent.org_id == o.org["id"], AuditEvent.action == "feature.updated")).all()
    assert len(ev) == 1 and ev[0].details["before"] == {} and ev[0].details["after"] == {"billing": False}
    # audit viewer is switchable but writing is not: disabling it hides the log, events keep being written
    o.req("PUT", "/v1/features/workspace", 200, json={"features": {"audit_log": False}})
    o.get("/v1/audit", 403)
    with session_scope() as db:
        n = len(db.scalars(select(AuditEvent).where(AuditEvent.org_id == o.org["id"], AuditEvent.action == "feature.updated")).all())
    assert n == 2
    admin = new_user("padmin")
    make_platform_admin(admin)
    admin.req("PUT", "/v1/platform/features", 200, json={"features": {"exports": False}})
    with session_scope() as db:
        assert db.scalar(select(AuditEvent).where(AuditEvent.org_id.is_(None), AuditEvent.action == "feature.updated"))
        assert db.get(PlatformSetting, "features").value == {"exports": False}


def test_cross_org_isolation(owner_with_org):
    a, b = owner_with_org(name="A"), owner_with_org(name="B")
    a.req("PUT", "/v1/features/workspace", 200, json={"features": {"dashboards": False}})
    a.get("/v1/dashboards", 403)
    b.get("/v1/dashboards", 200)
    assert b.get("/v1/org").json()["features"]["dashboards"] is True


def test_approvals_and_research_flags(owner_with_org):
    o = owner_with_org(demo=True)
    o.req("PUT", "/v1/features/workspace", 200, json={"features": {"approvals": False, "research": False}})
    o.get("/v1/approvals", 403)
    assert o.get("/v1/org").json()["web_research_available"] is False


def test_features_file_respected(tmp_path, monkeypatch, owner_with_org):
    f = tmp_path / "features.json"
    f.write_text('{"billing": false}')
    monkeypatch.setenv("NEXUS_FEATURES_FILE", str(f))
    o = owner_with_org()
    assert o.get("/v1/billing", 403).json()["code"] == "feature_disabled"
    feats = {x["key"]: x for x in o.get("/v1/features").json()["features"]}
    assert feats["billing"]["disabled_by"] == "platform"
