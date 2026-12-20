"""Authentication: registration, login, sessions, email verification, password reset, profile."""

import uuid
from datetime import timedelta

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, ConfigDict, EmailStr, Field
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from app.api.deps import DB, Auth, auth_rate_limit, client_ip
from app.api.errors import AppError, Conflict, Unauthorized
from app.config import get_settings
from app.models import AuthToken, Membership, Organization, User, UserSession, utcnow
from app.security.passwords import DUMMY_HASH, hash_password, password_problems, verify_password
from app.security.tokens import hash_token, new_token
from app.services.audit import audit
from app.services.mailer import queue_email

router = APIRouter(prefix="/v1/auth", tags=["auth"])

LOCK_AFTER = 8
LOCK_FOR = timedelta(minutes=15)


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class RegisterIn(Strict):
    email: EmailStr
    password: str = Field(min_length=1, max_length=256)
    full_name: str = Field(min_length=1, max_length=120)
    invitation_token: str | None = None


class LoginIn(Strict):
    email: EmailStr
    password: str = Field(min_length=1, max_length=256)


class EmailIn(Strict):
    email: EmailStr


class TokenIn(Strict):
    token: str = Field(min_length=10, max_length=200)


class ResetIn(Strict):
    token: str = Field(min_length=10, max_length=200)
    password: str = Field(min_length=1, max_length=256)


class ProfileIn(Strict):
    full_name: str = Field(min_length=1, max_length=120)


class ChangePasswordIn(Strict):
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=1, max_length=256)


def user_out(u: User) -> dict:
    return {"id": str(u.id), "email": u.email, "full_name": u.full_name,
            "email_verified": u.email_verified_at is not None, "is_platform_admin": u.is_platform_admin,
            "created_at": u.created_at.isoformat()}


def _issue_token(db, user: User, purpose: str, hours: int) -> str:
    token = new_token()
    db.add(AuthToken(user_id=user.id, purpose=purpose, token_hash=hash_token(token),
                     expires_at=utcnow() + timedelta(hours=hours)))
    return token


def _send_verification(db, user: User) -> None:
    token = _issue_token(db, user, "verify", 48)
    link = f"{get_settings().public_app_url}/verify-email?token={token}"
    queue_email(db, user.email, "Verify your NexusAI email",
                f"Hi {user.full_name},\n\nConfirm your email address for NexusAI:\n{link}\n\nThis link expires in 48 hours.")


def start_session(db, response: Response, request: Request, user: User) -> UserSession:
    s = get_settings()
    token = new_token()
    org_id = user.last_org_id
    live = (Membership.user_id == user.id, Organization.deleted_at.is_(None))
    if org_id and not db.scalar(select(Membership.id).join(Organization, Organization.id == Membership.org_id)
                                .where(Membership.org_id == org_id, *live)):
        org_id = None
    if not org_id:
        org_id = db.scalar(select(Membership.org_id).join(Organization, Organization.id == Membership.org_id)
                           .where(*live).order_by(Membership.created_at).limit(1))
    sess = UserSession(user_id=user.id, token_hash=hash_token(token), active_org_id=org_id,
                       user_agent=(request.headers.get("user-agent") or "")[:300], ip=client_ip(request),
                       expires_at=utcnow() + timedelta(hours=s.session_ttl_hours))
    db.add(sess)
    response.set_cookie(s.session_cookie_name, token, httponly=True, secure=s.cookie_secure, samesite="lax",
                        max_age=s.session_ttl_hours * 3600, path="/")
    return sess


@router.post("/register", status_code=201)
def register(body: RegisterIn, request: Request, response: Response, db: DB):
    auth_rate_limit(request, "register")
    email = body.email.lower()
    problems = password_problems(body.password, email)
    if problems:
        raise AppError(" ".join(problems), code="weak_password", status=422)
    if db.scalar(select(User).where(User.email == email)):
        raise Conflict("An account with this email already exists. Sign in or reset your password.")
    user = User(email=email, full_name=body.full_name, password_hash=hash_password(body.password))
    db.add(user)
    try:
        db.flush()
    except IntegrityError:  # concurrent registration with the same email
        db.rollback()
        raise Conflict("An account with this email already exists. Sign in or reset your password.") from None
    _send_verification(db, user)
    audit(db, "auth.register", actor_id=user.id, actor_email=email, ip=client_ip(request), resource_type="user", resource_id=user.id)
    if body.invitation_token:
        from app.api.routers.orgs import accept_invitation_for

        accept_invitation_for(db, user, body.invitation_token)
    start_session(db, response, request, user)
    return {"user": user_out(user)}


@router.post("/login")
def login(body: LoginIn, request: Request, response: Response, db: DB):
    auth_rate_limit(request, "login")
    email = body.email.lower()
    user = db.scalar(select(User).where(User.email == email))
    now = utcnow()
    if user and user.locked_until and user.locked_until > now:
        audit(db, "auth.login", actor_id=user.id, actor_email=email, ip=client_ip(request), outcome="denied",
              details={"reason": "locked"})
        db.commit()
        raise AppError("Too many failed attempts. Try again in a few minutes or reset your password.",
                       code="account_locked", status=429)
    ok = verify_password(user.password_hash if user else DUMMY_HASH, body.password)
    if not user or not ok:
        if user:
            user.failed_logins += 1
            if user.failed_logins >= LOCK_AFTER:
                user.locked_until, user.failed_logins = now + LOCK_FOR, 0
                audit(db, "auth.account_locked", actor_id=user.id, actor_email=email, ip=client_ip(request), outcome="denied",
                      details={"locked_minutes": int(LOCK_FOR.total_seconds() // 60)})
            audit(db, "auth.login", actor_id=user.id, actor_email=email, ip=client_ip(request), outcome="denied")
        db.commit()
        raise Unauthorized("Incorrect email or password.")
    user.failed_logins, user.locked_until = 0, None
    start_session(db, response, request, user)
    audit(db, "auth.login", actor_id=user.id, actor_email=email, ip=client_ip(request), resource_type="user", resource_id=user.id)
    return {"user": user_out(user)}


@router.post("/logout")
def logout(auth: Auth, response: Response, db: DB):
    auth.session.revoked_at = utcnow()
    response.delete_cookie(get_settings().session_cookie_name, path="/")
    audit(db, "auth.logout", actor_id=auth.user.id, actor_email=auth.user.email, ip=auth.ip)
    return {"ok": True}


@router.post("/logout-all")
def logout_all(auth: Auth, response: Response, db: DB):
    db.execute(update(UserSession).where(UserSession.user_id == auth.user.id, UserSession.revoked_at.is_(None))
               .values(revoked_at=utcnow()))
    response.delete_cookie(get_settings().session_cookie_name, path="/")
    audit(db, "auth.logout_all", actor_id=auth.user.id, actor_email=auth.user.email, ip=auth.ip)
    return {"ok": True}


@router.get("/me")
def me(auth: Auth, db: DB):
    rows = db.execute(
        select(Organization, Membership.role).join(Membership, Membership.org_id == Organization.id)
        .where(Membership.user_id == auth.user.id, Organization.deleted_at.is_(None)).order_by(Organization.name)
    ).all()
    active = auth.session.active_org_id
    return {
        "user": user_out(auth.user),
        "organizations": [{"id": str(o.id), "name": o.name, "slug": o.slug, "role": r, "plan": o.plan} for o, r in rows],
        "active_org_id": str(active) if active and any(o.id == active for o, _ in rows) else None,
    }


@router.get("/sessions")
def sessions(auth: Auth, db: DB):
    rows = db.scalars(select(UserSession).where(UserSession.user_id == auth.user.id, UserSession.revoked_at.is_(None),
                                                UserSession.expires_at > utcnow()).order_by(UserSession.last_seen_at.desc())).all()
    return [{"id": str(s.id), "user_agent": s.user_agent, "ip": s.ip, "created_at": s.created_at.isoformat(),
             "last_seen_at": s.last_seen_at.isoformat(), "current": s.id == auth.session.id} for s in rows]


@router.delete("/sessions/{session_id}")
def revoke_session(session_id: uuid.UUID, auth: Auth, db: DB):
    s = db.scalar(select(UserSession).where(UserSession.id == session_id, UserSession.user_id == auth.user.id))
    if s:
        s.revoked_at = utcnow()
        audit(db, "auth.session_revoked", actor_id=auth.user.id, actor_email=auth.user.email, ip=auth.ip, resource_id=session_id)
    return {"ok": True}


@router.post("/verify-email/request")
def request_verification(auth: Auth, db: DB):
    if auth.user.email_verified_at:
        return {"ok": True, "already_verified": True}
    _send_verification(db, auth.user)
    return {"ok": True}


@router.post("/verify-email/confirm")
def confirm_verification(body: TokenIn, db: DB, request: Request):
    t = db.scalar(select(AuthToken).where(AuthToken.token_hash == hash_token(body.token), AuthToken.purpose == "verify"))
    if not t or t.used_at or t.expires_at < utcnow():
        raise AppError("This verification link is invalid or has expired.", code="invalid_token", status=400)
    t.used_at = utcnow()
    user = db.get(User, t.user_id)
    user.email_verified_at = utcnow()
    audit(db, "auth.email_verified", actor_id=user.id, actor_email=user.email, ip=client_ip(request))
    return {"ok": True}


@router.post("/password/forgot")
def forgot_password(body: EmailIn, db: DB, request: Request):
    auth_rate_limit(request, "forgot")
    user = db.scalar(select(User).where(User.email == body.email.lower()))
    if user:
        token = _issue_token(db, user, "reset", 1)
        link = f"{get_settings().public_app_url}/reset-password?token={token}"
        queue_email(db, user.email, "Reset your NexusAI password",
                    f"Someone requested a password reset for your account.\n\nReset it here (valid 1 hour):\n{link}\n\n"
                    "If this wasn't you, ignore this email.")
        audit(db, "auth.password_reset_requested", actor_id=user.id, actor_email=user.email, ip=client_ip(request))
    # Same response either way: do not reveal which emails have accounts.
    return {"ok": True}


@router.post("/password/reset")
def reset_password(body: ResetIn, db: DB, request: Request):
    auth_rate_limit(request, "reset")
    t = db.scalar(select(AuthToken).where(AuthToken.token_hash == hash_token(body.token), AuthToken.purpose == "reset"))
    if not t or t.used_at or t.expires_at < utcnow():
        raise AppError("This reset link is invalid or has expired.", code="invalid_token", status=400)
    user = db.get(User, t.user_id)
    problems = password_problems(body.password, user.email)
    if problems:
        raise AppError(" ".join(problems), code="weak_password", status=422)
    t.used_at = utcnow()
    user.password_hash, user.failed_logins, user.locked_until = hash_password(body.password), 0, None
    user.email_verified_at = user.email_verified_at or utcnow()  # proved control of the mailbox
    db.execute(update(UserSession).where(UserSession.user_id == user.id, UserSession.revoked_at.is_(None)).values(revoked_at=utcnow()))
    audit(db, "auth.password_reset", actor_id=user.id, actor_email=user.email, ip=client_ip(request))
    return {"ok": True}


@router.patch("/profile")
def update_profile(body: ProfileIn, auth: Auth, db: DB):
    auth.user.full_name = body.full_name
    return {"user": user_out(auth.user)}


@router.post("/password/change")
def change_password(body: ChangePasswordIn, auth: Auth, db: DB):
    if not verify_password(auth.user.password_hash, body.current_password):
        raise AppError("Current password is incorrect.", code="invalid_password", status=400)
    problems = password_problems(body.new_password, auth.user.email)
    if problems:
        raise AppError(" ".join(problems), code="weak_password", status=422)
    auth.user.password_hash = hash_password(body.new_password)
    db.execute(update(UserSession).where(UserSession.user_id == auth.user.id, UserSession.id != auth.session.id,
                                         UserSession.revoked_at.is_(None)).values(revoked_at=utcnow()))
    audit(db, "auth.password_changed", actor_id=auth.user.id, actor_email=auth.user.email, ip=auth.ip)
    return {"ok": True}
