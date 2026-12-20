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


def verify_chain(db: Session, org_id: uuid.UUID) -> dict:
    rows = db.scalars(select(AuditEvent).where(AuditEvent.org_id == org_id).order_by(AuditEvent.id)).all()
    prev = ""
    for r in rows:
        if r.prev_hash != prev or _digest(prev, r) != r.hash:
            return {"valid": False, "broken_at": r.id, "checked": len(rows)}
        prev = r.hash
    return {"valid": True, "checked": len(rows)}
