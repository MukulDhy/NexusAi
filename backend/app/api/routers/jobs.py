"""Background job history, status, cancellation and retry."""

import uuid

from fastapi import APIRouter
from sqlalchemy import select

from app.api.deps import DB, Tenant, get_owned, require, TenantContext
from app.api.errors import AppError, NotFound
from app.models import Job, utcnow
from app.security.rbac import Perm
from app.services.audit import audit
from app.services.metrics import STALE_AFTER

router = APIRouter(prefix="/v1/jobs", tags=["jobs"])


def job_out(j: Job, detail: bool = False) -> dict:
    out = {"id": str(j.id), "kind": j.kind, "title": j.title, "status": j.status, "progress": j.progress,
            "progress_message": j.progress_message, "error": j.error, "result": j.result, "attempts": j.attempts,
            "max_attempts": j.max_attempts, "created_at": j.created_at.isoformat(),
            "started_at": j.started_at.isoformat() if j.started_at else None,
            "finished_at": j.finished_at.isoformat() if j.finished_at else None,
            "can_cancel": j.status in ("queued", "running"), "can_retry": j.status in ("failed", "cancelled"),
           "request_id": j.request_id, "stale": bool(j.status == "running" and j.locked_at and j.locked_at < utcnow() - STALE_AFTER)}
    if detail:
        out.update(history=j.history or [], locked_by=j.locked_by, locked_at=j.locked_at.isoformat() if j.locked_at else None,
                   run_after=j.run_after.isoformat() if j.run_after else None, cancel_requested=j.cancel_requested,
                   payload_keys=sorted((j.payload or {}).keys()))
    return out


def _visible(t, q):
    if t.role not in ("owner", "admin"):
        q = q.where(Job.created_by == t.user_id)
    return q


@router.get("")
def list_jobs(db: DB, t: TenantContext = require(Perm.JOBS_VIEW), status: str | None = None, kind: str | None = None,
              request_id: str | None = None):
    q = _visible(t, select(Job).where(Job.org_id == t.org_id))
    if status:
        q = q.where(Job.status == status)
    if kind:
        q = q.where(Job.kind == kind)
    if request_id:
        q = q.where(Job.request_id == request_id)
    return [job_out(j) for j in db.scalars(q.order_by(Job.created_at.desc()).limit(300))]


@router.get("/{job_id}")
def get_job(job_id: uuid.UUID, db: DB, t: TenantContext = require(Perm.VIEW)):
    j = get_owned(db, Job, job_id, t)
    if t.role not in ("owner", "admin") and j.created_by != t.user_id:
        raise NotFound("Not found.")  # same visibility rule as the list endpoint
    return job_out(j, detail=True)


def _check_owner(j: Job, t: Tenant):
    if t.role not in ("owner", "admin") and j.created_by != t.user_id:
        raise AppError("You can only manage your own jobs.", code="forbidden", status=403)


@router.post("/{job_id}/cancel")
def cancel(job_id: uuid.UUID, db: DB, t: TenantContext = require(Perm.JOBS_VIEW)):
    j = get_owned(db, Job, job_id, t)
    _check_owner(j, t)
    if j.status not in ("queued", "running"):
        raise AppError("This job is not running.", code="invalid_state", status=409)
    j.cancel_requested = True
    if j.status == "queued":
        j.status, j.finished_at = "cancelled", utcnow()
    audit(db, "job.cancelled", **t.audit_kwargs(), resource_type="job", resource_id=j.id, details={"kind": j.kind})
    return job_out(j)


@router.post("/{job_id}/retry")
def retry(job_id: uuid.UUID, db: DB, t: TenantContext = require(Perm.JOBS_VIEW)):
    j = get_owned(db, Job, job_id, t)
    _check_owner(j, t)
    if j.status not in ("failed", "cancelled"):
        raise AppError("Only failed or cancelled jobs can be retried.", code="invalid_state", status=409)
    j.history = [*(j.history or [])[-19:], {"event": "manual_retry", "at": utcnow().isoformat(), "by": t.user.email}]
    j.status, j.error, j.cancel_requested, j.attempts = "queued", None, False, 0
    j.run_after, j.finished_at, j.progress = utcnow(), None, 0
    audit(db, "job.retried", **t.audit_kwargs(), resource_type="job", resource_id=j.id, details={"kind": j.kind})
    return job_out(j)
