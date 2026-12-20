from fastapi.testclient import TestClient
from sqlalchemy import select

from app.db import session_scope
from app.models import EmailOutbox
from tests.conftest import Api, unique_email


def _latest_mail(email: str) -> str:
    with session_scope() as db:
        return db.scalars(select(EmailOutbox.body).where(EmailOutbox.to_email == email).order_by(EmailOutbox.created_at.desc())).first()


def test_register_login_me_logout(app):
    api = Api(TestClient(app))
    email = unique_email()
    r = api.post("/v1/auth/register", 201, json={"email": email, "password": "correct-horse-42", "full_name": "Asha"})
    assert r.json()["user"]["email_verified"] is False
    me = api.get("/v1/auth/me").json()
    assert me["user"]["email"] == email and me["organizations"] == []
    api.post("/v1/auth/logout")
    api.get("/v1/auth/me", 401)
    api.post("/v1/auth/login", json={"email": email, "password": "correct-horse-42"})
    api.get("/v1/auth/me")


def test_weak_password_and_duplicate_rejected(app):
    api = Api(TestClient(app))
    email = unique_email()
    api.post("/v1/auth/register", 422, json={"email": email, "password": "short", "full_name": "A"})
    api.post("/v1/auth/register", 201, json={"email": email, "password": "correct-horse-42", "full_name": "A"})
    api.post("/v1/auth/register", 409, json={"email": email, "password": "correct-horse-42", "full_name": "A"})


def test_wrong_password_same_message_and_lockout(app):
    api = Api(TestClient(app))
    email = unique_email()
    api.post("/v1/auth/register", 201, json={"email": email, "password": "correct-horse-42", "full_name": "A"})
    unknown = api.post("/v1/auth/login", 401, json={"email": unique_email(), "password": "whatever-123"}).json()
    wrong = api.post("/v1/auth/login", 401, json={"email": email, "password": "wrong-pass-123"}).json()
    assert unknown["message"] == wrong["message"]  # no account enumeration
    for _ in range(7):
        api.post("/v1/auth/login", 401, json={"email": email, "password": "wrong-pass-123"})
    r = api.post("/v1/auth/login", 429, json={"email": email, "password": "correct-horse-42"})
    assert r.json()["code"] == "account_locked"


def test_csrf_header_required_for_cookie_mutations(app):
    c = TestClient(app)
    api = Api(c)
    api.post("/v1/auth/register", 201, json={"email": unique_email(), "password": "correct-horse-42", "full_name": "A"})
    r = c.post("/v1/orgs", json={"name": "No CSRF"})
    assert r.status_code == 403


def test_email_verification_and_password_reset(app):
    api = Api(TestClient(app))
    email = unique_email()
    api.post("/v1/auth/register", 201, json={"email": email, "password": "correct-horse-42", "full_name": "A"})
    token = _latest_mail(email).split("token=")[1].split()[0]
    api.post("/v1/auth/verify-email/confirm", json={"token": token})
    assert api.get("/v1/auth/me").json()["user"]["email_verified"] is True
    api.post("/v1/auth/verify-email/confirm", 400, json={"token": token})  # single use

    other = Api(TestClient(app))
    other.post("/v1/auth/password/forgot", json={"email": email})
    reset = _latest_mail(email).split("token=")[1].split()[0]
    other.post("/v1/auth/password/reset", json={"token": reset, "password": "brand-new-pass-77"})
    api.get("/v1/auth/me", 401)  # all sessions revoked after reset
    other.post("/v1/auth/login", json={"email": email, "password": "brand-new-pass-77"})


def test_logout_all_sessions(app):
    email = unique_email()
    a, b = Api(TestClient(app)), Api(TestClient(app))
    a.post("/v1/auth/register", 201, json={"email": email, "password": "correct-horse-42", "full_name": "A"})
    b.post("/v1/auth/login", json={"email": email, "password": "correct-horse-42"})
    assert len(a.get("/v1/auth/sessions").json()) == 2
    a.post("/v1/auth/logout-all")
    b.get("/v1/auth/me", 401)
