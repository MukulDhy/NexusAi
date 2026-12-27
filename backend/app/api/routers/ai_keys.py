"""Personal AI provider keys.

Each key belongs to the signed-in user and is used only for that user's own AI work (chat, reports,
dashboards, evaluations they start), in any workspace they belong to. Keys are encrypted at rest,
never returned to the browser, never logged and never put into prompts. Only a 4-character hint is shown.
"""

import ipaddress
import socket
import uuid
from typing import Literal
from urllib.parse import urlparse

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.ai.gateway import PROVIDER_CATALOG, GatewayError, list_provider_models
from app.api.deps import DB, Auth
from app.features import feature_gate
from app.api.errors import AppError, NotFound
from app.config import get_settings
from app.models import UserAIKey, utcnow
from app.security.crypto import decrypt_secret, encrypt_secret
from app.services.audit import audit

router = APIRouter(prefix="/v1/me/ai-keys", tags=["ai-keys"], dependencies=[feature_gate("personal_ai_keys")])

ProviderName = Literal["anthropic", "openai", "gemini", "groq", "openrouter", "ollama"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class KeyCheck(Strict):
    provider: ProviderName
    api_key: str = Field(default="", max_length=500)
    base_url: str = Field(default="", max_length=500)


class KeySave(KeyCheck):
    model_fast: str = Field(default="", max_length=200)
    model_smart: str = Field(default="", max_length=200)
    activate: bool = True


class KeyUpdate(Strict):
    api_key: str | None = Field(default=None, max_length=500)
    base_url: str | None = Field(default=None, max_length=500)
    model_fast: str | None = Field(default=None, max_length=200)
    model_smart: str | None = Field(default=None, max_length=200)
    is_active: bool | None = None


def _base_url(provider: str, url: str) -> str:
    info = PROVIDER_CATALOG[provider]
    if not url or not info["custom_base_url"]:
        return ""
    if not get_settings().ai_allow_custom_base_urls:
        raise AppError("Custom model server addresses are disabled on this deployment.", code="invalid_input", status=422)
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.hostname or p.username or p.password:
        raise AppError("Enter an http(s) address such as http://localhost:11434/v1.", code="invalid_input", status=422)
    try:  # cloud metadata endpoints (169.254.169.254) and similar link-local services are never a model server
        for info_ in socket.getaddrinfo(p.hostname, None):
            ip = ipaddress.ip_address(info_[4][0].split("%")[0])
            if ip.is_link_local or ip.is_unspecified or ip.is_multicast:
                raise AppError("That address is not allowed.", code="invalid_input", status=422)
    except (socket.gaierror, ValueError):
        pass  # unresolved here; the provider call will report that it cannot be reached
    return url.rstrip("/")


def _check(provider: str, api_key: str) -> None:
    if PROVIDER_CATALOG[provider]["needs_key"] and not api_key:
        raise AppError("Enter your API key.", code="invalid_input", status=422)


def _out(k: UserAIKey) -> dict:
    info = PROVIDER_CATALOG.get(k.provider, {})
    return {"id": str(k.id), "provider": k.provider, "label": info.get("label", k.provider),
            "key_hint": k.key_hint, "has_key": bool(k.key_hint), "base_url": k.base_url,
            "model_fast": k.model_fast, "model_smart": k.model_smart, "is_active": k.is_active,
            "updated_at": k.updated_at.isoformat()}


def _hint(api_key: str) -> str:
    return ("…" + api_key[-4:]) if len(api_key) >= 8 else ("set" if api_key else "")


def _audit(db, auth, action: str, k: UserAIKey) -> None:
    audit(db, action, actor_id=auth.user.id, actor_email=auth.user.email, ip=auth.ip,
          resource_type="ai_key", resource_id=k.id, details={"provider": k.provider})


def _get(db, auth, key_id: uuid.UUID) -> UserAIKey:
    k = db.get(UserAIKey, key_id)
    if not k or k.user_id != auth.user.id:  # keys are private to their owner
        raise NotFound("Not found.")
    return k


def _deactivate_others(db, user_id, keep_id) -> None:
    for other in db.scalars(select(UserAIKey).where(UserAIKey.user_id == user_id, UserAIKey.id != keep_id)):
        other.is_active = False


@router.get("/providers")
def providers(auth: Auth):
    s = get_settings()
    return [{"provider": p, **{k: v for k, v in i.items()},
             "custom_base_url": i["custom_base_url"] and s.ai_allow_custom_base_urls} for p, i in PROVIDER_CATALOG.items()]


@router.get("")
def list_keys(auth: Auth, db: DB):
    rows = db.scalars(select(UserAIKey).where(UserAIKey.user_id == auth.user.id).order_by(UserAIKey.created_at))
    return [_out(k) for k in rows]


@router.post("/models")
def check_and_list_models(body: KeyCheck, auth: Auth):
    """Validate a key (before saving) by listing the models it can use."""
    _check(body.provider, body.api_key)
    try:
        return {"ok": True, "models": list_provider_models(body.provider, body.api_key, _base_url(body.provider, body.base_url))}
    except GatewayError as e:
        raise AppError(str(e), code="provider_error", status=400)


@router.get("/{key_id}/models")
def saved_key_models(key_id: uuid.UUID, auth: Auth, db: DB):
    k = _get(db, auth, key_id)
    try:
        return {"ok": True, "models": list_provider_models(k.provider, decrypt_secret(k.secret_encrypted).get("api_key", ""), k.base_url)}
    except GatewayError as e:
        raise AppError(str(e), code="provider_error", status=400)


@router.post("", status_code=201)
def save_key(body: KeySave, auth: Auth, db: DB):
    _check(body.provider, body.api_key)
    if not (body.model_fast or body.model_smart):
        raise AppError("Choose at least one model.", code="invalid_input", status=422)
    base = _base_url(body.provider, body.base_url)
    k = db.scalar(select(UserAIKey).where(UserAIKey.user_id == auth.user.id, UserAIKey.provider == body.provider))
    created = k is None
    if created:
        k = UserAIKey(user_id=auth.user.id, provider=body.provider)
        db.add(k)
    k.secret_encrypted = encrypt_secret({"api_key": body.api_key})
    k.key_hint = _hint(body.api_key)
    k.base_url, k.model_fast, k.model_smart = base, body.model_fast, body.model_smart
    k.updated_at = utcnow()
    db.flush()
    if body.activate:
        _deactivate_others(db, auth.user.id, k.id)
        k.is_active = True
    _audit(db, auth, "ai_key.created" if created else "ai_key.replaced", k)
    return _out(k)


@router.patch("/{key_id}")
def update_key(key_id: uuid.UUID, body: KeyUpdate, auth: Auth, db: DB):
    k = _get(db, auth, key_id)
    if body.api_key:
        k.secret_encrypted, k.key_hint = encrypt_secret({"api_key": body.api_key}), _hint(body.api_key)
    if body.base_url is not None:
        k.base_url = _base_url(k.provider, body.base_url)
    if body.model_fast is not None:
        k.model_fast = body.model_fast
    if body.model_smart is not None:
        k.model_smart = body.model_smart
    if not (k.model_fast or k.model_smart):
        raise AppError("Choose at least one model.", code="invalid_input", status=422)
    if body.is_active is not None:
        if body.is_active:
            _deactivate_others(db, auth.user.id, k.id)
        k.is_active = body.is_active
    k.updated_at = utcnow()
    _audit(db, auth, "ai_key.updated", k)
    return _out(k)


@router.delete("/{key_id}")
def delete_key(key_id: uuid.UUID, auth: Auth, db: DB):
    k = _get(db, auth, key_id)
    _audit(db, auth, "ai_key.deleted", k)
    db.delete(k)
    return {"ok": True}
