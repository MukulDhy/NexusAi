"""Audit trail writer. Rows are append-only (DB trigger) and hash-chained per org."""

import hashlib
import json
import uuid

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.models import AuditEvent, utcnow
from app.observability import current_request_id


def _digest(prev: str, e: AuditEvent) -> str:
    material = json.dumps(
        [prev, str(e.org_id), str(e.actor_user_id), e.action, e.resource_type, e.resource_id, e.outcome,
         e.created_at.isoformat(), e.details],
        sort_keys=True, default=str,
    )
    return hashlib.sha256(material.encode()).hexdigest()


def audit(
    db: Session,
    action: str,
    *,
    org_id: uuid.UUID | None = None,
    actor_id: uuid.UUID | None = None,
    actor_email: str = "",
    resource_type: str = "",
    resource_id: str | uuid.UUID = "",
    outcome: str = "success",
    ip: str = "",
    details: dict | None = None,
) -> AuditEvent:
    # Serialize chain writes per org with a transaction-scoped advisory lock.
    lock_key = int(hashlib.sha1(str(org_id).encode()).hexdigest()[:15], 16)
    db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": lock_key})
    prev = db.scalar(
        select(AuditEvent.hash)
        .where(AuditEvent.org_id == org_id if org_id else AuditEvent.org_id.is_(None))
        .order_by(AuditEvent.id.desc())
        .limit(1)
    ) or ""
    e = AuditEvent(
        org_id=org_id,
        actor_user_id=actor_id,
        actor_email=actor_email,
        action=action,
        resource_type=resource_type,
        resource_id=str(resource_id or ""),
        outcome=outcome,
        ip=ip,
        request_id=current_request_id(),
        details=details or {},
        created_at=utcnow(),
        prev_hash=prev,
    )
    e.hash = _digest(prev, e)
    db.add(e)
    db.flush()
    return e


# Actions worth a second look in the activity summary: access, keys, exports, deletions, feature/plan changes.
SENSITIVE_ACTIONS = (
    "member.role_changed", "member.removed", "member.invited", "member.invitation_revoked",
    "ai_key.created", "ai_key.replaced", "ai_key.updated", "ai_key.deleted",
    "feature.updated", "org.settings_changed", "org.deleted", "billing.plan_changed",
    "connection.created", "connection.updated", "connection.deleted",
    "document.deleted", "document.permissions_changed", "dashboard.deleted", "report.deleted", "automation.deleted",
    "dashboard.exported", "report.exported", "audit.exported", "query.rejected",
    "auth.password_changed", "auth.password_reset", "auth.logout_all",
)


def verify_chain(db: Session, org_id: uuid.UUID) -> dict:
    prev, checked = "", 0
    for r in db.scalars(select(AuditEvent).where(AuditEvent.org_id == org_id).order_by(AuditEvent.id)
                        .execution_options(yield_per=1000)):
        checked += 1
        if r.prev_hash != prev or _digest(prev, r) != r.hash:
            return {"valid": False, "broken_at": r.id, "checked": checked}
        prev = r.hash
    return {"valid": True, "checked": checked}
