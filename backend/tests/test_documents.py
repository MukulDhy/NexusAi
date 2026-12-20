"""Document ingestion, hybrid retrieval, permission-aware search, versioning and deletion."""

from app.ai.retrieval import hybrid_search
from app.db import session_scope
from tests.conftest import add_member, drain_jobs

POLICY = b"""# Travel Policy

## Flights
Employees may book economy class flights for trips under six hours. Business class requires director approval.

## Hotels
Hotel stays are reimbursed up to 7,500 rupees per night in metro cities.
"""


def _upload(api, name="travel.md", data=POLICY, expect=201):
    return api.post("/v1/documents", expect, files={"file": (name, data, "text/markdown")})


def test_upload_index_search_and_cite(owner_with_org):
    owner = owner_with_org()
    doc = _upload(owner).json()
    assert doc["status"] == "queued"
    drain_jobs()
    d = owner.get(f"/v1/documents/{doc['id']}").json()
    assert d["status"] == "indexed" and d["chunk_count"] >= 2
    content = owner.get(f"/v1/documents/{doc['id']}/content").json()
    assert {c["section"] for c in content["chunks"]} >= {"Flights", "Hotels"}
    with session_scope() as db:
        hits = hybrid_search(db, __import__("uuid").UUID(owner.org["id"]), "owner", "hotel reimbursement per night")
    assert hits and hits[0].section == "Hotels"


def test_duplicate_detection_and_versioning(owner_with_org):
    owner = owner_with_org()
    doc = _upload(owner).json()
    drain_jobs()
    r = _upload(owner, "copy.md", expect=409)
    assert r.json()["details"][0]["document_id"] == doc["id"]
    v2 = owner.post(f"/v1/documents/{doc['id']}/replace", 201,
                    files={"file": ("travel.md", POLICY + b"\n## Meals\nMeals up to 1,000 rupees per day.", "text/markdown")}).json()
    drain_jobs()
    assert v2["version"] == 2
    listing = owner.get("/v1/documents").json()["documents"]
    assert [d["id"] for d in listing] == [v2["id"]]  # only the current version is listed/searchable


def test_revoking_and_deleting_documents_removes_them_from_search(owner_with_org, new_user):
    import uuid

    owner = owner_with_org()
    viewer = new_user("viewer")
    add_member(owner, viewer, "viewer")
    doc = _upload(owner).json()
    drain_jobs()
    org_id = uuid.UUID(owner.org["id"])
    with session_scope() as db:
        assert hybrid_search(db, org_id, "viewer", "economy flights")
    owner.patch(f"/v1/documents/{doc['id']}", json={"access_roles": ["analyst"]})
    with session_scope() as db:
        assert hybrid_search(db, org_id, "viewer", "economy flights") == []
        assert hybrid_search(db, org_id, "analyst", "economy flights")
    viewer.get(f"/v1/documents/{doc['id']}", 404)
    owner.delete(f"/v1/documents/{doc['id']}")
    with session_scope() as db:
        assert hybrid_search(db, org_id, "owner", "economy flights") == []


def test_unsupported_and_failed_documents(owner_with_org):
    owner = owner_with_org()
    owner.post("/v1/documents", 415, files={"file": ("virus.exe", b"MZ...", "application/octet-stream")})
    bad = owner.post("/v1/documents", 201, files={"file": ("broken.pdf", b"%PDF-1.4 not really", "application/pdf")}).json()
    drain_jobs()
    d = owner.get(f"/v1/documents/{bad['id']}").json()
    assert d["status"] == "failed" and d["error"]
    owner.post(f"/v1/documents/{bad['id']}/retry")
