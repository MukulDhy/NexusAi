"""Approval center."""

import uuid
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.api.deps import DB, Tenant, get_owned, require, TenantContext
from app.features import feature_gate
from app.api.errors import AppError, Forbidden
from app.models import Approval, Automation, User, utcnow
from app.security.rbac import Perm
from app.services.approvals import execute, expire_stale
from app.services.audit import audit

router = APIRouter(prefix="/v1/approvals", tags=["approvals"], dependencies=[feature_gate("approvals")])


class DecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    decision: Literal["approve", "reject"]
    note: str = Field(default="", max_length=2000)


def approval_out(db, a: Approval) -> dict:
    req = db.get(User, a.requested_by) if a.requested_by else None
    dec = db.get(User, a.decided_by) if a.decided_by else None
    return {"id": str(a.id), "action": a.action, "title": a.title, "reason": a.reason, "details": a.details,
            "destination": a.destination, "risks": a.risks, "status": a.status,
            "requested_by": req.email if req else None, "decided_by": dec.email if dec else None,
            "decision_note": a.decision_note, "created_at": a.created_at.isoformat(), "expires_at": a.expires_at.isoformat(),
            "decided_at": a.decided_at.isoformat() if a.decided_at else None,
            "executed_at": a.executed_at.isoformat() if a.executed_at else None}


@router.get("")
def list_approvals(db: DB, t: TenantContext = require(Perm.VIEW), status: str | None = None):
    expire_stale(db, t.org_id)
    q = select(Approval).where(Approval.org_id == t.org_id)
    if not t.can(Perm.APPROVALS_DECIDE):
        q = q.where(Approval.requested_by == t.user_id)
    if status:
        q = q.where(Approval.status == status)
    return [approval_out(db, a) for a in db.scalars(q.order_by(Approval.created_at.desc()).limit(200))]


@router.post("/{aid}")
def decide(aid: uuid.UUID, body: DecisionIn, db: DB, t: TenantContext = require(Perm.APPROVALS_DECIDE)):
    expire_stale(db, t.org_id)
    a = db.scalar(select(Approval).where(Approval.id == aid, Approval.org_id == t.org_id).with_for_update())
    if not a:
        get_owned(db, Approval, aid, t)  # raises 404
    if a.status != "pending":
        raise AppError(f"This request is already {a.status}.", code="invalid_state", status=409)
    if a.requested_by == t.user_id and t.role != "owner":
        raise Forbidden("You cannot approve your own request; ask another administrator.")
    a.decided_by, a.decided_at, a.decision_note = t.user_id, utcnow(), body.note
    if body.decision == "reject":
        a.status = "rejected"
        if a.action == "activate_automation":
            auto = db.get(Automation, uuid.UUID(a.details["automation_id"]))
            if auto and auto.status == "pending_approval":
                auto.status = "draft"
        audit(db, "approval.rejected", **t.audit_kwargs(), resource_type="approval", resource_id=a.id, details={"action": a.action})
        return approval_out(db, a)
    a.status = "approved"
    audit(db, "approval.approved", **t.audit_kwargs(), resource_type="approval", resource_id=a.id, details={"action": a.action})
    try:
        execute(db, a)
    except ValueError as e:
        raise AppError(str(e), code="action_failed", status=409)
    return approval_out(db, a)


@router.post("/{aid}/cancel")
def cancel(aid: uuid.UUID, db: DB, t: TenantContext = require(Perm.VIEW)):
    a = get_owned(db, Approval, aid, t)
    if a.requested_by != t.user_id and not t.can(Perm.APPROVALS_DECIDE):
        raise Forbidden("You cannot cancel this request.")
    if a.status != "pending":
        raise AppError(f"This request is already {a.status}.", code="invalid_state", status=409)
    a.status = "cancelled"
    audit(db, "approval.cancelled", **t.audit_kwargs(), resource_type="approval", resource_id=a.id)
    return approval_out(db, a)
