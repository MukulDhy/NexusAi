"""Test setup: a dedicated nexus_test database (schema rebuilt per session via Alembic),
a deterministic fake LLM provider, and helpers for authenticated clients."""

import os
import tempfile
import uuid

os.environ["NEXUS_ENV"] = "test"
os.environ.setdefault("NEXUS_DATABASE_URL", "postgresql+psycopg://nexus:nexus_dev_password@localhost:55432/nexus_test")
os.environ["NEXUS_STORAGE_DIR"] = tempfile.mkdtemp(prefix="nexus-test-")
# The shipped features.json has some modules off; the suite covers every module, so it runs with everything on.
os.environ["NEXUS_FEATURES_FILE"] = os.path.join(os.path.dirname(__file__), "..", "config", "features.full.json")
os.environ["NEXUS_RATE_LIMIT_PER_MINUTE"] = "100000"
os.environ["NEXUS_AUTH_RATE_LIMIT_PER_MINUTE"] = "100000"
for k in ("NEXUS_ANTHROPIC_API_KEY", "NEXUS_OPENAI_API_KEY", "NEXUS_COMPAT_BASE_URL", "NEXUS_SEARCH_PROVIDER"):
    os.environ[k] = ""

import pytest  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402

from app.config import BACKEND_DIR, get_settings  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def database():
    url = get_settings().database_url
    eng = create_engine(url)
    with eng.begin() as c:
        c.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public; CREATE EXTENSION IF NOT EXISTS vector"))
    eng.dispose()
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.attributes["url"] = url
    cfg.attributes["skip_logging"] = True
    command.upgrade(cfg, "head")
    yield


@pytest.fixture(scope="session", autouse=True)
def fake_llm(database):
    from app.ai.gateway import Gateway, set_gateway
    from tests.fakes import RuleProvider

    g = Gateway()
    g.register(RuleProvider(), ["fake:fast", "fake:smart"], fast="fake:fast", smart="fake:smart")
    set_gateway(g)
    yield g
    set_gateway(None)


@pytest.fixture
def app():
    from app.main import create_app

    return create_app()


class Api:
    """Thin wrapper adding the CSRF header and raising on unexpected status codes."""

    def __init__(self, client: TestClient):
        self.c = client

    def req(self, method, url, expect=None, **kw):
        headers = kw.pop("headers", {})
        headers.setdefault("X-Requested-With", "nexus")
        r = self.c.request(method, url, headers=headers, **kw)
        if expect is not None:
            assert r.status_code == expect, f"{method} {url} -> {r.status_code}: {r.text[:500]}"
        return r

    def get(self, url, expect=200, **kw):
        return self.req("GET", url, expect, **kw)

    def post(self, url, expect=200, **kw):
        return self.req("POST", url, expect, **kw)

    def patch(self, url, expect=200, **kw):
        return self.req("PATCH", url, expect, **kw)

    def delete(self, url, expect=200, **kw):
        return self.req("DELETE", url, expect, **kw)


def unique_email(prefix="user") -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}@example.com"


@pytest.fixture
def new_user(app):
    """Factory: registered + signed-in API client."""
    clients = []

    def make(prefix="user", password="correct-horse-42"):
        c = TestClient(app)
        clients.append(c)
        api = Api(c)
        email = unique_email(prefix)
        api.post("/v1/auth/register", 201, json={"email": email, "password": password, "full_name": prefix.title()})
        api.email, api.password = email, password
        return api

    yield make
    for c in clients:
        c.close()


@pytest.fixture
def owner_with_org(new_user):
    def make(demo=False, name="Acme", plan="free"):
        api = new_user("owner")
        org = api.post("/v1/orgs", 201, json={"name": f"{name} {uuid.uuid4().hex[:4]}", "with_demo_data": demo}).json()
        if plan != "free":
            api.post("/v1/billing/plan", json={"plan": plan, "idempotency_key": uuid.uuid4().hex})
        api.org = org
        return api
    return make


def drain_jobs(max_jobs=100):
    """Run queued background jobs synchronously."""
    import app.services.handlers  # noqa: F401
    from app.services.jobs import run_one

    n = 0
    while n < max_jobs and run_one():
        n += 1
    return n


def add_member(owner: Api, member: Api, role: str):
    inv = owner.post("/v1/org/invitations", 201, json={"email": member.email, "role": role}).json()
    # Read the invitation token from the outbox (development mailer)
    from app.db import session_scope
    from app.models import EmailOutbox
    from sqlalchemy import select

    with session_scope() as db:
        body = db.scalars(select(EmailOutbox.body).where(EmailOutbox.to_email == member.email)
                          .order_by(EmailOutbox.created_at.desc())).first()
    token = body.split("token=")[1].split()[0]
    member.post("/v1/invitations/accept", json={"token": token})
    return inv
