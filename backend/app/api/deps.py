"""Request dependencies: authentication, tenant context, permission checks, rate limits.

TenantContext is the only way routes obtain an org id. It is derived from the server-side
session (never from a client-supplied header or body field) and re-validated against the
memberships table on every request, so removing a member takes effect immediately.
"""

import time
import uuid
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import timedelta
from threading import Lock
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.errors import Forbidden, NotFound, RateLimited, Unauthorized
from app.config import get_settings
from app.db import get_db
from app.models import Membership, Organization, User, UserSession, utcnow
from app.security.rbac import Perm, has_perm, role_can_access_source
from app.security.tokens import hash_token

# scope="function": commit (and its errors) happen before the response is sent, so a client never
# sees success for a write that did not persist, and its next request reads its own writes.
DB = Annotated[Session, Depends(get_db, scope="function")]

UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


@dataclass
class AuthContext:
    user: User
    session: UserSession
    ip: str


@dataclass
class TenantContext:
    user: User
    session: UserSession
    org: Organization
    role: str
    ip: str

    @property
    def org_id(self) -> uuid.UUID:
        return self.org.id

    @property
    def user_id(self) -> uuid.UUID:
        return self.user.id

    def can(self, perm: Perm) -> bool:
        return has_perm(self.role, perm)

    def require(self, perm: Perm) -> None:
        if not self.can(perm):
            raise Forbidden("Your role does not allow this action.")

    def can_access_source(self, access_roles: list[str]) -> bool:
        return role_can_access_source(self.role, access_roles)

    def audit_kwargs(self) -> dict:
        return {"org_id": self.org_id, "actor_id": self.user_id, "actor_email": self.user.email, "ip": self.ip}


def client_ip(request: Request) -> str:
    return request.client.host if request.client else ""


def _rate_limit(key: str, limit: int | None = None) -> None:
    limit = limit if limit is not None else get_settings().rate_limit_per_minute
    now = time.monotonic()
    with _rl_lock:
        q = _rl[key]
        while q and now - q[0] > 60:
            q.popleft()
        if len(q) >= limit:
            raise RateLimited("Too many requests. Please slow down.")
        q.append(now)


def auth_rate_limit(request: Request, scope: str) -> None:
    """Throttle unauthenticated endpoints (login, register, password reset) per client IP."""
    _rate_limit(f"{scope}:{client_ip(request)}", get_settings().auth_rate_limit_per_minute)


_rl: dict[str, deque] = defaultdict(deque)
_rl_lock = Lock()


def get_auth(request: Request, db: DB) -> AuthContext:
    token = request.cookies.get(get_settings().session_cookie_name)
    if not token:
        auth = request.headers.get("authorization", "")
        if auth.lower().startswith("bearer "):
            token = auth[7:]
    if not token:
        raise Unauthorized("Sign in to continue.")
    # CSRF: cookie-authenticated unsafe requests must carry a custom header, which a
    # cross-site form post cannot set. Combined with SameSite=Lax cookies.
    if request.method in UNSAFE_METHODS and request.cookies.get(get_settings().session_cookie_name):
        if request.headers.get("x-requested-with") != "nexus":
            raise Forbidden("Missing CSRF header.")
    s = db.scalar(select(UserSession).where(UserSession.token_hash == hash_token(token)))
    now = utcnow()
    if not s or s.revoked_at or s.expires_at < now:
        raise Unauthorized("Your session has expired. Sign in again.")
    user = db.get(User, s.user_id)
    if not user:
        raise Unauthorized("Sign in to continue.")
    if (now - s.last_seen_at) > timedelta(minutes=5):
        s.last_seen_at = now
    _rate_limit(f"user:{user.id}")
    return AuthContext(user=user, session=s, ip=client_ip(request))


Auth = Annotated[AuthContext, Depends(get_auth)]


def get_tenant(auth: Auth, db: DB) -> TenantContext:
    org_id = auth.session.active_org_id
    if not org_id:
        raise Forbidden("Select or create a workspace first.", code="no_workspace")
    m = db.scalar(select(Membership).where(Membership.org_id == org_id, Membership.user_id == auth.user.id))
    org = db.get(Organization, org_id)
    if not m or not org or org.deleted_at:
        raise Forbidden("You no longer have access to this workspace.", code="no_workspace")
    return TenantContext(user=auth.user, session=auth.session, org=org, role=m.role, ip=auth.ip)


Tenant = Annotated[TenantContext, Depends(get_tenant)]


def require(perm: Perm):
    def dep(t: Tenant) -> TenantContext:
        t.require(perm)
        return t

    return Depends(dep)


def get_owned(db: Session, model, obj_id: uuid.UUID, t: TenantContext):
    """Load a tenant-owned object or 404. Objects from other orgs are indistinguishable
    from missing ones (no existence leak)."""
    obj = db.get(model, obj_id)
    if obj is None or getattr(obj, "org_id", None) != t.org_id:
        raise NotFound("Not found.")
    return obj
