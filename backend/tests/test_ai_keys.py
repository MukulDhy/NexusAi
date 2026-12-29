"""Personal AI provider keys: private to their owner, encrypted, and used only for the owner's own requests."""

import pytest
from sqlalchemy import select

from tests.conftest import add_member, drain_jobs
from tests.fakes import RuleProvider
from tests.test_chat import _ask

SECRET = "AIzaSy-test-secret-key-1234"


class GeminiFake(RuleProvider):
    name = "gemini"


def test_personal_key_is_private_encrypted_and_used_only_for_its_owner(owner_with_org, new_user, monkeypatch):
    import app.ai.gateway as gw_mod

    built = []

    def fake_build(provider, api_key, base_url="", timeout=None):
        built.append((provider, api_key))
        return GeminiFake()

    monkeypatch.setattr(gw_mod, "build_provider", fake_build)

    owner = owner_with_org(demo=True, plan="team")
    drain_jobs()
    member = new_user("analyst")
    add_member(owner, member, "analyst")

    assert {p["provider"] for p in owner.get("/v1/me/ai-keys/providers").json()} == {
        "anthropic", "openai", "gemini", "groq", "openrouter", "ollama"}
    owner.post("/v1/me/ai-keys", 422, json={"provider": "gemini", "api_key": "", "model_smart": "gemini-2.5-pro"})
    owner.post("/v1/me/ai-keys", 422, json={"provider": "gemini", "api_key": SECRET})  # no model chosen
    owner.post("/v1/me/ai-keys", 422, json={"provider": "ollama", "base_url": "file:///etc/passwd", "model_fast": "llama3"})
    k = owner.post("/v1/me/ai-keys", 201, json={"provider": "gemini", "api_key": SECRET,
                                                "model_fast": "gemini-2.5-flash", "model_smart": "gemini-2.5-pro"}).json()
    assert k["key_hint"] == "…1234" and k["is_active"]
    listed = owner.get("/v1/me/ai-keys")
    assert SECRET not in listed.text and SECRET[:-4] not in listed.text
    assert owner.get("/v1/org").json()["ai_source"] == "personal"

    # Encrypted at rest
    from app.db import session_scope
    from app.models import ModelCall, UserAIKey

    with session_scope() as db:
        row = db.scalar(select(UserAIKey).where(UserAIKey.id == k["id"]))
        assert SECRET.encode() not in row.secret_encrypted

    # Another member can neither see nor change it, and their requests do not use it
    assert member.get("/v1/me/ai-keys").json() == []
    member.patch(f"/v1/me/ai-keys/{k['id']}", 404, json={"is_active": False})
    member.delete(f"/v1/me/ai-keys/{k['id']}", 404)
    assert member.get("/v1/org").json()["ai_source"] == "deployment"

    conv = owner.post("/v1/conversations", 201, json={}).json()
    done, _ = _ask(owner, conv["id"], "What is our monthly revenue?")
    assert done["payload"]["status"] == "ok"
    assert built and all(b == ("gemini", SECRET) for b in built)

    n_built = len(built)
    mconv = member.post("/v1/conversations", 201, json={}).json()
    _ask(member, mconv["id"], "What is our monthly revenue?")
    assert len(built) == n_built  # the member's run never touched the owner's key

    with session_scope() as db:
        calls = set(db.execute(select(ModelCall.provider, ModelCall.model).where(ModelCall.org_id == owner.org["id"])).all())
    assert ("gemini", "gemini-2.5-pro") in calls and ("fake", "smart") in calls

    # Deactivating falls back to the deployment model; deleting removes it
    owner.patch(f"/v1/me/ai-keys/{k['id']}", json={"is_active": False})
    assert owner.get("/v1/org").json()["ai_source"] == "deployment"
    owner.delete(f"/v1/me/ai-keys/{k['id']}")
    assert owner.get("/v1/me/ai-keys").json() == []


def test_model_listing_reports_rejected_key(owner_with_org, monkeypatch):
    import httpx

    import app.ai.gateway as gw_mod

    class R:
        status_code = 401

    monkeypatch.setattr(gw_mod.httpx, "get", lambda *a, **kw: R())
    owner = owner_with_org()
    r = owner.post("/v1/me/ai-keys/models", 400, json={"provider": "openai", "api_key": "sk-bad"}).json()
    assert "rejected" in r["message"]

    class OK:
        status_code = 200

        def json(self):
            return {"data": [{"id": "models/gemini-2.5-flash"}, {"id": "models/gemini-2.5-pro"}]}

    monkeypatch.setattr(gw_mod.httpx, "get", lambda *a, **kw: OK())
    assert owner.post("/v1/me/ai-keys/models", json={"provider": "gemini", "api_key": "x" * 20}).json()["models"] == [
        "gemini-2.5-flash", "gemini-2.5-pro"]
    _ = httpx


def _stream(monkeypatch, status=200, lines=(), text=""):
    """Replace the HTTP client with one canned streamed reply; returns the requests it receives."""
    import httpx

    sent = []

    body = text

    class Stream:
        text = body
        status_code = status

        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return text.encode()
        def iter_lines(self): return iter(lines)

    class Client:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False

        def stream(self, method, url, json, headers):
            sent.append((url, json, headers))
            return Stream()

    monkeypatch.setattr(httpx, "Client", Client)
    return sent


def _groq():
    from app.ai.gateway import PROVIDER_CATALOG, build_provider

    return build_provider("groq", "gsk-test"), PROVIDER_CATALOG["groq"]["smart"]


def test_groq_request_and_stream(monkeypatch):
    sent = _stream(monkeypatch, lines=[
        'data: {"choices": [{"delta": {"reasoning": "thinking"}}]}',
        'data: {"choices": [{"delta": {"content": "{\\"a\\": 1}"}}]}',
        'data: {"choices": [{"delta": {}}], "x_groq": {"usage": {"prompt_tokens": 7, "completion_tokens": 3}}}',
        "data: [DONE]"])
    p, model = _groq()
    r = p.complete(model, "s", [], max_tokens=8000, effort="low", json_mode=True, on_text=None, cancel=None)
    [(url, body, headers)] = sent
    assert url == "https://api.groq.com/openai/v1/chat/completions" and headers["Authorization"] == "Bearer gsk-test"
    assert body["model"] == "openai/gpt-oss-120b" and body["max_completion_tokens"] == 8000
    assert "max_tokens" not in body and "response_format" not in body
    assert r.text == '{"a": 1}' and (r.tokens_in, r.tokens_out) == (7, 3)  # reasoning is not part of the answer


@pytest.mark.parametrize("status,words", [(429, "Groq is rate limiting"), (413, "larger than Groq allows")])
def test_groq_limits_are_explained(monkeypatch, status, words):
    from app.ai.gateway import GatewayError

    _stream(monkeypatch, status)
    p, model = _groq()
    with pytest.raises(GatewayError, match=words) as e:
        p.complete(model, "s", [], max_tokens=10, effort="low", json_mode=False, on_text=None, cancel=None)
    assert e.value.transient  # limits are per model, so the user's other model is tried


@pytest.mark.parametrize("status,text", [(429, '{"error": {"type": "insufficient_quota", "code": "credit_balance_exhausted"}}'), (402, "")])
def test_used_up_credit_is_not_called_a_rate_limit(monkeypatch, status, text):
    from app.ai.gateway import GatewayError

    _stream(monkeypatch, status, text=text)
    p, model = _groq()
    with pytest.raises(GatewayError, match="no credit left") as e:
        p.complete(model, "s", [], max_tokens=10, effort="low", json_mode=False, on_text=None, cancel=None)
    assert "Wait a minute" not in str(e.value)
