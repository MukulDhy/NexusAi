"""Organizations (workspaces), switching, settings, members and invitations."""

import re
import uuid
from datetime import timedelta
from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, EmailStr, Field
from sqlalchemy import func, select

from app.ai.gateway import get_gateway, load_user_route
from app import features as fx
from app.ai.research import research_available
from app.api.deps import DB, Auth, Tenant, get_owned, require, TenantContext
from app.features import feature_gate
from app.api.errors import AppError, Conflict, Forbidden, NotFound
from app.config import get_settings
from app.models import Invitation, Membership, Organization, User, utcnow
from app.security.rbac import Perm, Role, can_assign
from app.security.tokens import hash_token, new_token
from app.services.audit import audit
from app.services.mailer import queue_email
from app.services.plans import check_quota

router = APIRouter(prefix="/v1", tags=["organizations"])

RoleName = Literal["owner", "admin", "analyst", "viewer"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class OrgCreate(Strict):
    name: str = Field(min_length=2, max_length=120)
    with_demo_data: bool = True


class SwitchIn(Strict):
    org_id: uuid.UUID


class AISettings(Strict):
    model_fast: str | None = None
    model_smart: str | None = None
    monthly_budget_usd: float | None = Field(default=None, ge=0, le=100000)


class OrgUpdate(Strict):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    web_research_enabled: bool | None = None
    suggestions_enabled: bool | None = None
    ai: AISettings | None = None
    data_retention_days: int | None = Field(default=None, ge=7, le=3650)


class InviteIn(Strict):
    email: EmailStr
    role: RoleName


class RoleIn(Strict):
    role: RoleName


class AcceptIn(Strict):
    token: str = Field(min_length=10, max_length=200)


def _slug(db, name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:50] or "workspace"
    slug, i = base, 1
    while db.scalar(select(Organization.id).where(Organization.slug == slug)):
        i += 1
        slug = f"{base}-{i}"
    return slug


def org_out(o: Organization, role: str | None = None) -> dict:
    st = o.settings or {}
    return {"id": str(o.id), "name": o.name, "slug": o.slug, "plan": o.plan, "role": role,
            "settings": {"web_research_enabled": bool(st.get("web_research_enabled")),
                         "suggestions_enabled": bool(st.get("suggestions_enabled")), "ai": st.get("ai", {}),
                         "data_retention_days": st.get("data_retention_days")},
            "created_at": o.created_at.isoformat()}


@router.post("/orgs", status_code=201)
def create_org(body: OrgCreate, auth: Auth, db: DB):
    owned = db.scalar(select(func.count()).select_from(Membership).join(Organization, Organization.id == Membership.org_id)
                      .where(Membership.user_id == auth.user.id, Membership.role == "owner", Organization.deleted_at.is_(None)))
    if owned >= 10:
        raise AppError("You can own at most 10 workspaces.", code="limit", status=400)
    org = Organization(name=body.name, slug=_slug(db, body.name), settings={"web_research_enabled": False, "ai": {}})
    db.add(org)
    db.flush()
    db.add(Membership(org_id=org.id, user_id=auth.user.id, role="owner"))
    auth.session.active_org_id = org.id
    auth.user.last_org_id = org.id
    audit(db, "org.created", org_id=org.id, actor_id=auth.user.id, actor_email=auth.user.email, ip=auth.ip,
          resource_type="organization", resource_id=org.id)
    # Demo data is offered only while the platform allows it (a new workspace has no overrides yet).
    if body.with_demo_data and fx.is_enabled(db, None, "demo_data"):
        from app.services.demo import provision_demo

        provision_demo(db, org, auth.user.id)
    return org_out(org, "owner")


@router.post("/orgs/switch")
def switch_org(body: SwitchIn, auth: Auth, db: DB):
    m = db.scalar(select(Membership).join(Organization, Organization.id == Membership.org_id)
                  .where(Membership.org_id == body.org_id, Membership.user_id == auth.user.id, Organization.deleted_at.is_(None)))
    if not m:
        raise NotFound("Workspace not found.")
    auth.session.active_org_id = body.org_id
    auth.user.last_org_id = body.org_id
    return {"ok": True, "active_org_id": str(body.org_id), "role": m.role}


@router.get("/org")
def current_org(t: Tenant, db: DB):
    gw = get_gateway()
    personal = load_user_route(t.user_id) is not None
    eff = fx.effective(db, t.org)
    return {**org_out(t.org, t.role), "features": {k: v["enabled"] for k, v in eff.items()},
            "available_models": gw.available_models(), "model_defaults": gw.defaults,
            "ai_enabled": personal or gw.enabled, "ai_source": "personal" if personal else ("deployment" if gw.enabled else None), "web_research_available": research_available() and eff["research"]["enabled"],
            "permissions": sorted(p.value for p in Perm if t.can(p))}


@router.patch("/org")
def update_org(body: OrgUpdate, t: Tenant, db: DB):
    changes = body.model_dump(exclude_none=True)
    if "name" in changes:
        t.require(Perm.ORG_MANAGE)
        t.org.name = body.name
    settings = dict(t.org.settings or {})
    if body.web_research_enabled is not None or body.suggestions_enabled is not None or body.ai is not None:
        t.require(Perm.AI_CONFIGURE)
    if body.web_research_enabled is not None:
        settings["web_research_enabled"] = body.web_research_enabled
    if body.suggestions_enabled is not None:
        settings["suggestions_enabled"] = body.suggestions_enabled
    if body.ai is not None:
        models = set(get_gateway().available_models())
        ai = dict(settings.get("ai", {}))
        for k in ("model_fast", "model_smart"):
            v = getattr(body.ai, k)
            if v is not None:
                if v and v not in models:
                    raise AppError(f"Model {v} is not configured on this deployment.", code="invalid_model", status=422)
                ai[k] = v or None
        if body.ai.monthly_budget_usd is not None:
            ai["monthly_budget_usd"] = body.ai.monthly_budget_usd
        settings["ai"] = ai
    if body.data_retention_days is not None:
        t.require(Perm.ORG_MANAGE)
        settings["data_retention_days"] = body.data_retention_days
    t.org.settings = settings
    audit(db, "org.settings_changed", **t.audit_kwargs(), resource_type="organization", resource_id=t.org_id,
          details={"fields": sorted(changes)})
    return org_out(t.org, t.role)


@router.delete("/org")
def delete_org(t: Tenant, db: DB):
    t.require(Perm.ORG_MANAGE)
    t.org.deleted_at = utcnow()
    audit(db, "org.deleted", **t.audit_kwargs(), resource_type="organization", resource_id=t.org_id)
    t.session.active_org_id = None
    return {"ok": True, "note": "Workspace scheduled for deletion; data is purged by the retention job."}


# ---------------- members ----------------


@router.get("/org/members")
def members(t: Tenant, db: DB):
    rows = db.scalars(select(Membership).where(Membership.org_id == t.org_id).order_by(Membership.created_at)).all()
    return [{"id": str(m.id), "user_id": str(m.user_id), "email": m.user.email, "full_name": m.user.full_name,
             "role": m.role, "joined_at": m.created_at.isoformat(), "is_you": m.user_id == t.user_id} for m in rows]


def _owner_count(db, org_id) -> int:
    # Serialise concurrent role changes/removals so two owners cannot both demote/leave at once.
    db.execute(select(Organization.id).where(Organization.id == org_id).with_for_update())
    return db.scalar(select(func.count()).select_from(Membership).where(Membership.org_id == org_id, Membership.role == "owner"))


@router.patch("/org/members/{member_id}")
def change_role(member_id: uuid.UUID, body: RoleIn, db: DB, t: TenantContext = require(Perm.MEMBERS_MANAGE)):
    m = get_owned(db, Membership, member_id, t)
    if not can_assign(t.role, m.role) or not can_assign(t.role, body.role):
        raise Forbidden("You cannot change this member's role.")
    if m.role == "owner" and body.role != "owner" and _owner_count(db, t.org_id) <= 1:
        raise Conflict("A workspace must keep at least one owner.")
    old = m.role
    m.role = body.role
    audit(db, "member.role_changed", **t.audit_kwargs(), resource_type="membership", resource_id=m.id,
          details={"user": m.user.email, "from": old, "to": body.role})
    return {"ok": True}


@router.delete("/org/members/{member_id}")
def remove_member(member_id: uuid.UUID, db: DB, t: Tenant):
    m = get_owned(db, Membership, member_id, t)
    if m.user_id != t.user_id:
        t.require(Perm.MEMBERS_MANAGE)
        if not can_assign(t.role, m.role):
            raise Forbidden("You cannot remove this member.")
    if m.role == "owner" and _owner_count(db, t.org_id) <= 1:
        raise Conflict("Transfer ownership before the last owner leaves.")
    audit(db, "member.removed", **t.audit_kwargs(), resource_type="membership", resource_id=m.id,
          details={"user": m.user.email, "role": m.role})
    db.delete(m)
    return {"ok": True}


# ---------------- invitations ----------------


@router.get("/org/invitations")
def invitations(db: DB, t: TenantContext = require(Perm.MEMBERS_MANAGE)):
    rows = db.scalars(select(Invitation).where(Invitation.org_id == t.org_id, Invitation.accepted_at.is_(None),
                                               Invitation.revoked_at.is_(None), Invitation.expires_at > utcnow())).all()
    return [{"id": str(i.id), "email": i.email, "role": i.role, "expires_at": i.expires_at.isoformat()} for i in rows]


@router.post("/org/invitations", status_code=201, dependencies=[feature_gate("team_invites")])
def invite(body: InviteIn, db: DB, t: TenantContext = require(Perm.MEMBERS_MANAGE)):
    if not can_assign(t.role, body.role):
        raise Forbidden("You cannot invite members with this role.")
    email = body.email.lower()
    existing = db.scalar(select(Membership).join(User).where(Membership.org_id == t.org_id, User.email == email))
    if existing:
        raise Conflict("This person is already a member.")
    check_quota(db, t.org, "members")
    token = new_token()
    inv = Invitation(org_id=t.org_id, email=email, role=body.role, token_hash=hash_token(token), invited_by=t.user_id,
                     expires_at=utcnow() + timedelta(days=7))
    db.add(inv)
    link = f"{get_settings().public_app_url}/invite?token={token}"
    queue_email(db, email, f"You're invited to {t.org.name} on NexusAI",
                f"{t.user.full_name or t.user.email} invited you to join {t.org.name} as {body.role}.\n\n"
                f"Accept the invitation: {link}\n\nThis link expires in 7 days.", org_id=t.org_id)
    audit(db, "member.invited", **t.audit_kwargs(), resource_type="invitation", details={"email": email, "role": body.role})
    db.flush()
    return {"id": str(inv.id), "email": email, "role": body.role}


@router.delete("/org/invitations/{inv_id}")
def revoke_invitation(inv_id: uuid.UUID, db: DB, t: TenantContext = require(Perm.MEMBERS_MANAGE)):
    inv = get_owned(db, Invitation, inv_id, t)
    inv.revoked_at = utcnow()
    audit(db, "member.invitation_revoked", **t.audit_kwargs(), resource_type="invitation", resource_id=inv.id)
    return {"ok": True}


def accept_invitation_for(db, user: User, token: str) -> Membership:
    inv = db.scalar(select(Invitation).where(Invitation.token_hash == hash_token(token)))
    if not inv or inv.accepted_at or inv.revoked_at or inv.expires_at < utcnow():
        raise AppError("This invitation is invalid or has expired.", code="invalid_invitation", status=400)
    org = db.get(Organization, inv.org_id)
    if not org or org.deleted_at:
        raise AppError("This workspace no longer exists.", code="invalid_invitation", status=400)
    if inv.email != user.email:
        raise Forbidden("This invitation was sent to a different email address.")
    m = db.scalar(select(Membership).where(Membership.org_id == inv.org_id, Membership.user_id == user.id))
    if not m:
        m = Membership(org_id=inv.org_id, user_id=user.id, role=inv.role)
        db.add(m)
    inv.accepted_at = utcnow()
    # Inviting proves the address received mail.
    user.email_verified_at = user.email_verified_at or utcnow()
    user.last_org_id = inv.org_id
    audit(db, "member.joined", org_id=inv.org_id, actor_id=user.id, actor_email=user.email,
          resource_type="membership", details={"role": inv.role})
    db.flush()
    return m


@router.get("/invitations/preview")
def preview_invitation(token: str, db: DB):
    inv = db.scalar(select(Invitation).where(Invitation.token_hash == hash_token(token)))
    if not inv or inv.accepted_at or inv.revoked_at or inv.expires_at < utcnow():
        raise AppError("This invitation is invalid or has expired.", code="invalid_invitation", status=400)
    org = db.get(Organization, inv.org_id)
    if not org or org.deleted_at:
        raise AppError("This invitation is invalid or has expired.", code="invalid_invitation", status=400)
    return {"org_name": org.name, "email": inv.email, "role": inv.role,
            "has_account": bool(db.scalar(select(User.id).where(User.email == inv.email)))}


@router.post("/invitations/accept")
def accept_invitation(body: AcceptIn, auth: Auth, db: DB, request: Request):
    m = accept_invitation_for(db, auth.user, body.token)
    auth.session.active_org_id = m.org_id
    return {"ok": True, "org_id": str(m.org_id)}


_ = Role
