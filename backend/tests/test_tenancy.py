"""Organisation isolation and role-based access control."""

from tests.conftest import add_member


def test_cross_tenant_access_is_not_found(owner_with_org, new_user):
    a = owner_with_org(demo=True, name="Alpha")
    b = owner_with_org(demo=False, name="Beta")
    conn_id = a.get("/v1/connections").json()[0]["id"]
    docs = a.get("/v1/documents").json()["documents"]
    conv = a.post("/v1/conversations", 201, json={}).json()

    b.get(f"/v1/connections/{conn_id}", 404)
    b.get(f"/v1/connections/{conn_id}/schema", 404)
    b.post(f"/v1/connections/{conn_id}/query", 404, json={"sql": "SELECT 1"})
    b.get(f"/v1/documents/{docs[0]['id']}", 404)
    b.get(f"/v1/conversations/{conv['id']}", 404)
    assert b.get("/v1/connections").json() == []
    assert b.get("/v1/documents").json()["documents"] == []
    # switching into a workspace you do not belong to is refused
    b.post("/v1/orgs/switch", 404, json={"org_id": a.org["id"]})


def test_member_of_two_orgs_can_switch(owner_with_org, new_user):
    a = owner_with_org(name="Alpha")
    b = owner_with_org(name="Beta")
    m = new_user("member")
    add_member(a, m, "analyst")
    add_member(b, m, "viewer")
    orgs = m.get("/v1/auth/me").json()["organizations"]
    assert {o["role"] for o in orgs} == {"analyst", "viewer"}
    m.post("/v1/orgs/switch", json={"org_id": a.org["id"]})
    assert m.get("/v1/org").json()["role"] == "analyst"
    m.post("/v1/orgs/switch", json={"org_id": b.org["id"]})
    assert m.get("/v1/org").json()["role"] == "viewer"


def test_role_permissions(owner_with_org, new_user):
    owner = owner_with_org(demo=True, plan="team")
    viewer, analyst, admin = new_user("viewer"), new_user("analyst"), new_user("admin")
    add_member(owner, viewer, "viewer")
    add_member(owner, analyst, "analyst")
    add_member(owner, admin, "admin")

    conn = {"name": "x", "config": {"host": "localhost", "database": "x", "username": "x"}}
    viewer.post("/v1/connections", 403, json=conn)
    analyst.post("/v1/connections", 403, json=conn)
    viewer.post("/v1/conversations", 403, json={})
    analyst.post("/v1/conversations", 201, json={})
    analyst.get("/v1/audit", 403)
    admin.get("/v1/audit")
    viewer.get("/v1/dashboards")  # viewers can view shared content

    members = owner.get("/v1/org/members").json()
    admin_member = next(m for m in members if m["email"] == admin.email)
    owner_member = next(m for m in members if m["email"] == owner.email)
    # admins cannot promote to owner or modify owners
    admin.patch(f"/v1/org/members/{admin_member['id']}", 403, json={"role": "owner"})
    admin.patch(f"/v1/org/members/{owner_member['id']}", 403, json={"role": "viewer"})
    # the last owner cannot be demoted
    owner.patch(f"/v1/org/members/{owner_member['id']}", 409, json={"role": "admin"})
    # billing is owner-only
    admin.post("/v1/billing/plan", 403, json={"plan": "team", "idempotency_key": "k-12345678"})


def test_removed_member_loses_access_immediately(owner_with_org, new_user):
    owner = owner_with_org()
    m = new_user("member")
    add_member(owner, m, "analyst")
    m.get("/v1/org")
    member_id = next(x["id"] for x in owner.get("/v1/org/members").json() if x["email"] == m.email)
    owner.delete(f"/v1/org/members/{member_id}")
    m.get("/v1/org", 403)


def test_source_access_roles_hide_connection(owner_with_org, new_user):
    owner = owner_with_org(demo=True)
    analyst = new_user("analyst")
    add_member(owner, analyst, "analyst")
    conn_id = owner.get("/v1/connections").json()[0]["id"]
    assert len(analyst.get("/v1/connections").json()) == 1
    owner.patch(f"/v1/connections/{conn_id}", json={"access_roles": ["viewer"]})
    assert analyst.get("/v1/connections").json() == []
    analyst.post(f"/v1/connections/{conn_id}/query", 404, json={"sql": "SELECT COUNT(*) FROM orders"})


def test_member_quota_counts_pending_invitations(owner_with_org):
    owner = owner_with_org()  # free plan: 3 members
    owner.post("/v1/org/invitations", 201, json={"email": "a1@example.com", "role": "viewer"})
    owner.post("/v1/org/invitations", 201, json={"email": "a2@example.com", "role": "viewer"})
    r = owner.post("/v1/org/invitations", 429, json={"email": "a3@example.com", "role": "viewer"})
    assert r.json()["code"] == "quota_exceeded"
