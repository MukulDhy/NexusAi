"""Audit log viewer, filters, activity summary, integrity verification and export."""

import csv
import io
import json
from datetime import datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from sqlalchemy import Text, cast, func, or_, select

from app.api.deps import DB, TenantContext, require
from app.api.errors import NotFound
from app.features import feature_gate
from app.models import AuditEvent, Job, Membership, Run, utcnow
from app.security.rbac import Perm
from app.services.audit import SENSITIVE_ACTIONS, audit, verify_chain

router = APIRouter(prefix="/v1/audit", tags=["audit"], dependencies=[feature_gate("audit_log")])


def _query(t, action=None, actor=None, outcome=None, since=None, until=None, resource_type=None, resource_id=None,
           request_id=None, q=None, sensitive=False):
    """Every audit query starts from the caller's org; nothing here can widen that."""
    stmt = select(AuditEvent).where(AuditEvent.org_id == t.org_id)
    if action:
        stmt = stmt.where(AuditEvent.action.startswith(action, autoescape=True))
    if actor:
        stmt = stmt.where(AuditEvent.actor_email.icontains(actor, autoescape=True))
    if outcome:
        stmt = stmt.where(AuditEvent.outcome == outcome)
    if resource_type:
        stmt = stmt.where(AuditEvent.resource_type == resource_type)
    if resource_id:
        stmt = stmt.where(AuditEvent.resource_id == resource_id)
    if request_id:
        stmt = stmt.where(AuditEvent.request_id == request_id)
    if sensitive:
        stmt = stmt.where(AuditEvent.action.in_(SENSITIVE_ACTIONS))
    if since:
        stmt = stmt.where(AuditEvent.created_at >= since)
    if until:
        stmt = stmt.where(AuditEvent.created_at <= until)
    if q:
        stmt = stmt.where(or_(AuditEvent.action.icontains(q, autoescape=True), AuditEvent.actor_email.icontains(q, autoescape=True),
                              AuditEvent.resource_id.icontains(q, autoescape=True), AuditEvent.request_id == q,
                              cast(AuditEvent.details, Text).icontains(q, autoescape=True)))
    return stmt


def event_out(e: AuditEvent) -> dict:
    return {"id": e.id, "action": e.action, "actor_email": e.actor_email, "resource_type": e.resource_type,
            "resource_id": e.resource_id, "outcome": e.outcome, "ip": e.ip, "request_id": e.request_id,
            "details": e.details, "created_at": e.created_at.isoformat(), "sensitive": e.action in SENSITIVE_ACTIONS}


def diff_of(details: dict) -> list[dict]:
    """Before/after view of a change event, from the shapes the app writes (before/after dicts, from/to pairs)."""
    d = details or {}
    if isinstance(d.get("before"), dict) and isinstance(d.get("after"), dict):
        b, a = d["before"], d["after"]
        return [{"field": k, "before": b.get(k), "after": a.get(k)} for k in sorted(set(b) | set(a)) if b.get(k) != a.get(k)]
    if "from" in d and "to" in d:
        return [{"field": "value", "before": d["from"], "after": d["to"]}]
    return []


class Filters:
    """Shared query-string filters for list and export."""

    def __init__(self, action: str | None = None, actor: str | None = None, outcome: str | None = None,
                 resource_type: str | None = None, resource_id: str | None = None, request_id: str | None = None,
                 q: str | None = Query(None, max_length=200), sensitive: bool = False,
                 since: datetime | None = None, until: datetime | None = None):
        self.kw = dict(action=action, actor=actor, outcome=outcome, resource_type=resource_type, resource_id=resource_id,
                       request_id=request_id, q=q, sensitive=sensitive, since=since, until=until)


@router.get("")
def list_events(db: DB, t: TenantContext = require(Perm.AUDIT_VIEW), f: Filters = Depends(), before_id: int | None = None,
                limit: int = 100):
    q = _query(t, **f.kw)
    if before_id:
        q = q.where(AuditEvent.id < before_id)
    limit = min(max(limit, 1), 500)
    rows = db.scalars(q.order_by(AuditEvent.id.desc()).limit(limit)).all()
    return {"events": [event_out(e) for e in rows], "next_before_id": rows[-1].id if len(rows) == limit else None}


@router.get("/facets")
def facets(db: DB, t: TenantContext = require(Perm.AUDIT_VIEW)):
    """Distinct values for the filter dropdowns (this org only)."""
    def distinct(col):
        return [v for (v,) in db.execute(select(col).where(AuditEvent.org_id == t.org_id, col != "")
                                         .group_by(col).order_by(func.count().desc()).limit(100))]
    return {"resource_types": sorted(distinct(AuditEvent.resource_type)), "actions": sorted(distinct(AuditEvent.action)),
            "sensitive_actions": list(SENSITIVE_ACTIONS)}


@router.get("/verify")
def verify(db: DB, t: TenantContext = require(Perm.AUDIT_VIEW)):
    """Read-only integrity check (does not record the result)."""
    return {**verify_chain(db, t.org_id), "verified_at": utcnow().isoformat()}


@router.post("/verify")
def verify_and_record(db: DB, t: TenantContext = require(Perm.AUDIT_VIEW)):
    """Run the integrity check and remember when it ran and what it found, for the status badge."""
    res = {**verify_chain(db, t.org_id), "verified_at": utcnow().isoformat(), "verified_by": t.user.email}
    t.org.settings = {**(t.org.settings or {}), "audit_verification": res}
    return res


@router.get("/status")
def status(db: DB, t: TenantContext = require(Perm.AUDIT_VIEW)):
    """Last recorded verification (without re-running it) and the size of the log."""
    total, latest = db.execute(select(func.count(), func.max(AuditEvent.id)).where(AuditEvent.org_id == t.org_id)).one()
    return {"last_verification": (t.org.settings or {}).get("audit_verification"), "events": total, "latest_event_id": latest}


@router.get("/summary")
def summary(db: DB, t: TenantContext = require(Perm.AUDIT_VIEW), days: int = 7):
    days = min(max(days, 1), 90)
    since = utcnow() - timedelta(days=days)
    base = [AuditEvent.org_id == t.org_id, AuditEvent.created_at >= since]
    per_day = db.execute(select(func.date_trunc("day", AuditEvent.created_at).label("d"), AuditEvent.outcome, func.count())
                         .where(*base).group_by("d", AuditEvent.outcome).order_by("d")).all()
    days_map: dict[str, dict] = {}
    for d, outcome, n in per_day:
        row = days_map.setdefault(d.date().isoformat(), {"date": d.date().isoformat(), "events": 0, "denied": 0, "failure": 0})
        row["events"] += n
        if outcome in ("denied", "failure"):
            row[outcome] += n
    top_actors = db.execute(select(AuditEvent.actor_email, func.count()).where(*base, AuditEvent.actor_email != "")
                            .group_by(AuditEvent.actor_email).order_by(func.count().desc()).limit(10)).all()
    top_actions = db.execute(select(AuditEvent.action, func.count()).where(*base).group_by(AuditEvent.action)
                             .order_by(func.count().desc()).limit(10)).all()
    by_outcome = dict(db.execute(select(AuditEvent.outcome, func.count()).where(*base).group_by(AuditEvent.outcome)).all())
    sens_counts = db.execute(select(AuditEvent.action, func.count()).where(*base, AuditEvent.action.in_(SENSITIVE_ACTIONS))
                             .group_by(AuditEvent.action).order_by(func.count().desc())).all()
    recent_sensitive = db.scalars(select(AuditEvent).where(*base, AuditEvent.action.in_(SENSITIVE_ACTIONS))
                                  .order_by(AuditEvent.id.desc()).limit(25)).all()
    return {
        "days": days, "total": sum(by_outcome.values()), "by_outcome": by_outcome,
        "per_day": list(days_map.values()),
        "top_actors": [{"actor": a, "events": n} for a, n in top_actors],
        "top_actions": [{"action": a, "events": n} for a, n in top_actions],
        "sensitive": {"total": sum(n for _, n in sens_counts), "by_action": [{"action": a, "events": n} for a, n in sens_counts],
                      "recent": [event_out(e) for e in recent_sensitive]},
        "auth": auth_events(db, t.org_id, since),
    }


def auth_events(db, org_id, since) -> dict:
    """Sign-in activity of this workspace's members. Auth events carry no org id (they happen before a workspace is
    chosen), so they are matched through membership; other workspaces' users never appear."""
    members = select(Membership.user_id).where(Membership.org_id == org_id)
    reason_col = AuditEvent.details["reason"].as_string().label("reason")
    rows = db.execute(select(AuditEvent.action, AuditEvent.outcome, reason_col, func.count())
                      .where(AuditEvent.org_id.is_(None), AuditEvent.actor_user_id.in_(members), AuditEvent.created_at >= since,
                             AuditEvent.action.startswith("auth."))
                      .group_by(AuditEvent.action, AuditEvent.outcome, reason_col)).all()
    out = {"logins": 0, "failed_logins": 0, "lockouts": 0, "locked_attempts": 0, "password_changes": 0, "password_resets": 0}
    for action, outcome, reason, n in rows:
        if action == "auth.login":
            if outcome == "success":
                out["logins"] += n
            elif reason and "locked" in reason:
                out["locked_attempts"] += n
            else:
                out["failed_logins"] += n
        elif action == "auth.account_locked":
            out["lockouts"] += n
        elif action == "auth.password_changed":
            out["password_changes"] += n
        elif action == "auth.password_reset":
            out["password_resets"] += n
    return out


@router.get("/export", dependencies=[feature_gate("exports")])
def export(db: DB, t: TenantContext = require(Perm.AUDIT_VIEW), f: Filters = Depends(), format: Literal["csv", "json"] = "csv"):
    rows = db.scalars(_query(t, **f.kw).order_by(AuditEvent.id).limit(50000)).all()
    audit(db, "audit.exported", **t.audit_kwargs(), resource_type="audit_log", details={"format": format, "rows": len(rows)})
    if format == "json":
        data = [{**event_out(e), "prev_hash": e.prev_hash, "hash": e.hash} for e in rows]
        return Response(json.dumps(data, indent=1), media_type="application/json",
                        headers={"Content-Disposition": 'attachment; filename="audit-log.json"'})
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["id", "created_at", "action", "actor_email", "resource_type", "resource_id", "outcome", "ip", "request_id", "details", "hash"])

    def safe(v):  # neutralise spreadsheet formula injection from user-controlled text
        v = "" if v is None else str(v)
        return "'" + v if v[:1] in ("=", "+", "-", "@", "\t", "\r") else v

    for e in rows:
        w.writerow([e.id, e.created_at.isoformat(), safe(e.action), safe(e.actor_email), safe(e.resource_type),
                    safe(e.resource_id), safe(e.outcome), safe(e.ip), safe(e.request_id),
                    safe(json.dumps(e.details, default=str)), e.hash])
    return Response(buf.getvalue(), media_type="text/csv", headers={"Content-Disposition": 'attachment; filename="audit-log.csv"'})


@router.get("/{event_id}")
def get_event(event_id: int, db: DB, t: TenantContext = require(Perm.AUDIT_VIEW)):
    e = db.get(AuditEvent, event_id)
    if e is None or e.org_id != t.org_id:
        raise NotFound("Not found.")
    related, runs, jobs = [], [], []
    if e.request_id:
        related = db.scalars(select(AuditEvent).where(AuditEvent.org_id == t.org_id, AuditEvent.request_id == e.request_id,
                                                      AuditEvent.id != e.id).order_by(AuditEvent.id).limit(50)).all()
        runs = [str(i) for i in db.scalars(select(Run.id).where(Run.org_id == t.org_id, Run.request_id == e.request_id).limit(20))]
        jobs = [str(i) for i in db.scalars(select(Job.id).where(Job.org_id == t.org_id, Job.request_id == e.request_id).limit(20))]
    if e.resource_type == "run" and e.resource_id and e.resource_id not in runs:
        runs.append(e.resource_id)
    if e.resource_type == "job" and e.resource_id and e.resource_id not in jobs:
        jobs.append(e.resource_id)
    return {**event_out(e), "prev_hash": e.prev_hash, "hash": e.hash, "diff": diff_of(e.details),
            "related_events": [event_out(r) for r in related], "run_ids": runs, "job_ids": jobs}
