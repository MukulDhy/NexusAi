"""Audit log viewer, integrity verification and export."""

import csv
import io
from datetime import datetime

from fastapi import APIRouter
from fastapi.responses import Response
from sqlalchemy import select

from app.api.deps import DB, Tenant, require, TenantContext
from app.features import feature_gate
from app.models import AuditEvent
from app.security.rbac import Perm
from app.services.audit import verify_chain

router = APIRouter(prefix="/v1/audit", tags=["audit"], dependencies=[feature_gate("audit_log")])


def _query(t, action, actor, outcome, since, until):
    q = select(AuditEvent).where(AuditEvent.org_id == t.org_id)
    if action:
        q = q.where(AuditEvent.action.ilike(f"{action}%"))
    if actor:
        q = q.where(AuditEvent.actor_email.ilike(f"%{actor}%"))
    if outcome:
        q = q.where(AuditEvent.outcome == outcome)
    if since:
        q = q.where(AuditEvent.created_at >= since)
    if until:
        q = q.where(AuditEvent.created_at <= until)
    return q


def event_out(e: AuditEvent) -> dict:
    return {"id": e.id, "action": e.action, "actor_email": e.actor_email, "resource_type": e.resource_type,
            "resource_id": e.resource_id, "outcome": e.outcome, "ip": e.ip, "request_id": e.request_id,
            "details": e.details, "created_at": e.created_at.isoformat()}


@router.get("")
def list_events(db: DB, t: TenantContext = require(Perm.AUDIT_VIEW), action: str | None = None, actor: str | None = None,
                outcome: str | None = None, since: datetime | None = None, until: datetime | None = None,
                before_id: int | None = None, limit: int = 100):
    q = _query(t, action, actor, outcome, since, until)
    if before_id:
        q = q.where(AuditEvent.id < before_id)
    limit = min(max(limit, 1), 500)
    rows = db.scalars(q.order_by(AuditEvent.id.desc()).limit(limit)).all()
    return {"events": [event_out(e) for e in rows], "next_before_id": rows[-1].id if len(rows) == limit else None}


@router.get("/verify")
def verify(db: DB, t: TenantContext = require(Perm.AUDIT_VIEW)):
    return verify_chain(db, t.org_id)


@router.get("/export", dependencies=[feature_gate("exports")])
def export(db: DB, t: TenantContext = require(Perm.AUDIT_VIEW), action: str | None = None, actor: str | None = None,
           outcome: str | None = None, since: datetime | None = None, until: datetime | None = None):
    rows = db.scalars(_query(t, action, actor, outcome, since, until).order_by(AuditEvent.id).limit(50000)).all()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["id", "created_at", "action", "actor_email", "resource_type", "resource_id", "outcome", "ip", "request_id", "hash"])
    def safe(v):  # neutralise spreadsheet formula injection from user-controlled text
        v = "" if v is None else str(v)
        return "'" + v if v[:1] in ("=", "+", "-", "@", "\t", "\r") else v

    for e in rows:
        w.writerow([e.id, e.created_at.isoformat(), safe(e.action), safe(e.actor_email), safe(e.resource_type),
                    safe(e.resource_id), safe(e.outcome), safe(e.ip), safe(e.request_id), e.hash])
    return Response(buf.getvalue(), media_type="text/csv", headers={"Content-Disposition": 'attachment; filename="audit-log.csv"'})
