"""Administration & monitoring: org health, AI usage, traces, evaluations; platform overview."""

import uuid
from datetime import timedelta
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import case, func, select

from app.api.deps import DB, Auth, Tenant, get_owned, require, TenantContext
from app.features import feature_gate
from app.api.errors import Forbidden
from app.models import (
    Connection, Conversation, Document, EvalRun, Job, Membership, Message, ModelCall, Organization, Run, ToolCall, User, utcnow,
)
from app.observability import metrics
from app.security.rbac import Perm
from app.services import jobs

router = APIRouter(prefix="/v1", tags=["admin"])


class EvalIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    suites: list[Literal["policy", "retrieval", "sql", "rag", "agent"]] = Field(
        default=["policy", "retrieval", "sql", "rag", "agent"], max_length=5)


def _pct(values: list[int], p: float):
    v = sorted(x for x in values if x is not None)
    return v[min(len(v) - 1, int(len(v) * p))] if v else None


@router.get("/admin/overview")
def overview(db: DB, t: TenantContext = require(Perm.AUDIT_VIEW), days: int = 7):
    since = utcnow() - timedelta(days=min(max(days, 1), 90))
    runs = db.execute(select(Run.status, Run.latency_ms, Run.ttft_ms, Run.cost_usd, Run.intent)
                      .where(Run.org_id == t.org_id, Run.started_at >= since, Run.kind == "chat")).all()
    lat = [r[1] for r in runs if r[1] is not None]
    tool = db.execute(select(ToolCall.tool, func.count(), func.sum(case((ToolCall.status.in_(["error", "failed"]), 1), else_=0)),
                             func.avg(ToolCall.duration_ms))
                      .where(ToolCall.org_id == t.org_id, ToolCall.started_at >= since).group_by(ToolCall.tool)).all()
    fb = db.execute(select(Message.feedback, func.count()).where(Message.org_id == t.org_id, Message.created_at >= since,
                                                                Message.feedback.isnot(None)).group_by(Message.feedback)).all()
    job_counts = db.execute(select(Job.status, func.count()).where(Job.org_id == t.org_id, Job.created_at >= since)
                            .group_by(Job.status)).all()
    daily = db.execute(select(func.date_trunc("day", Run.started_at).label("d"), func.count(), func.avg(Run.latency_ms),
                              func.sum(Run.cost_usd))
                       .where(Run.org_id == t.org_id, Run.started_at >= since).group_by("d").order_by("d")).all()
    return {
        "counts": {
            "members": db.scalar(select(func.count()).select_from(Membership).where(Membership.org_id == t.org_id)),
            "connections": db.scalar(select(func.count()).select_from(Connection).where(Connection.org_id == t.org_id)),
            "documents": db.scalar(select(func.count()).select_from(Document).where(Document.org_id == t.org_id, Document.is_current)),
            "conversations": db.scalar(select(func.count()).select_from(Conversation).where(Conversation.org_id == t.org_id)),
        },
        "runs": {
            "total": len(runs),
            "failed": sum(1 for r in runs if r[0] == "failed"),
            "cancelled": sum(1 for r in runs if r[0] == "cancelled"),
            "p50_latency_ms": _pct(lat, 0.5), "p95_latency_ms": _pct(lat, 0.95),
            "p95_ttft_ms": _pct([r[2] for r in runs if r[2]], 0.95),
            "cost_usd": round(sum(r[3] or 0 for r in runs), 4),
            "avg_cost_usd": round(sum(r[3] or 0 for r in runs) / len(runs), 5) if runs else 0,
            "by_intent": {i: sum(1 for r in runs if r[4] == i) for i in {r[4] for r in runs}},
        },
        "tools": [{"tool": tl, "calls": n, "failures": int(f or 0), "avg_ms": int(a or 0)} for tl, n, f, a in tool],
        "feedback": {"positive": next((n for v, n in fb if v == 1), 0), "negative": next((n for v, n in fb if v == -1), 0)},
        "jobs": dict(job_counts),
        "daily": [{"date": d.date().isoformat(), "runs": n, "avg_latency_ms": int(a or 0), "cost_usd": round(float(c or 0), 4)}
                  for d, n, a, c in daily],
        "process": metrics.snapshot(),
    }


@router.get("/admin/runs")
def runs(db: DB, t: TenantContext = require(Perm.AUDIT_VIEW), status: str | None = None):
    q = select(Run, User.email).join(User, User.id == Run.user_id, isouter=True).where(Run.org_id == t.org_id)
    if status:
        q = q.where(Run.status == status)
    rows = db.execute(q.order_by(Run.started_at.desc()).limit(200)).all()
    return [{"id": str(r.id), "kind": r.kind, "status": r.status, "intent": r.intent, "user": email,
             "latency_ms": r.latency_ms, "ttft_ms": r.ttft_ms, "cost_usd": round(r.cost_usd, 5),
             "tokens_in": r.tokens_in, "tokens_out": r.tokens_out, "error": r.error, "started_at": r.started_at.isoformat()}
            for r, email in rows]


@router.get("/admin/runs/{run_id}")
def trace(run_id: uuid.UUID, db: DB, t: TenantContext = require(Perm.AUDIT_VIEW)):
    r = get_owned(db, Run, run_id, t)
    tools = db.scalars(select(ToolCall).where(ToolCall.run_id == r.id).order_by(ToolCall.started_at)).all()
    calls = db.scalars(select(ModelCall).where(ModelCall.run_id == r.id).order_by(ModelCall.created_at)).all()
    return {
        "run": {"id": str(r.id), "kind": r.kind, "status": r.status, "intent": r.intent, "error": r.error,
                "latency_ms": r.latency_ms, "ttft_ms": r.ttft_ms, "cost_usd": r.cost_usd,
                "started_at": r.started_at.isoformat(), "finished_at": r.finished_at.isoformat() if r.finished_at else None},
        "tool_calls": [{"tool": c.tool, "label": c.label, "status": c.status, "duration_ms": c.duration_ms, "input": c.input,
                        "output": c.output, "error": c.error, "started_at": c.started_at.isoformat()} for c in tools],
        "model_calls": [{"task": c.task, "provider": c.provider, "model": c.model, "prompt_version": c.prompt_version,
                         "tokens_in": c.tokens_in, "tokens_out": c.tokens_out, "cost_usd": c.cost_usd,
                         "latency_ms": c.latency_ms, "ok": c.ok, "error": c.error} for c in calls],
    }


@router.get("/admin/evals", dependencies=[feature_gate("evaluations")])
def list_evals(db: DB, t: TenantContext = require(Perm.AI_CONFIGURE)):
    rows = db.scalars(select(EvalRun).where(EvalRun.org_id == t.org_id).order_by(EvalRun.created_at.desc()).limit(50)).all()
    return [{"id": str(e.id), "suite": e.suite, "dataset_version": e.dataset_version, "model": e.model_config_label,
             "summary": e.summary, "created_at": e.created_at.isoformat()} for e in rows]


@router.get("/admin/evals/{eval_id}", dependencies=[feature_gate("evaluations")])
def get_eval(eval_id: uuid.UUID, db: DB, t: TenantContext = require(Perm.AI_CONFIGURE)):
    e = db.get(EvalRun, eval_id)
    if not e or e.org_id != t.org_id:
        from app.api.errors import NotFound

        raise NotFound("Not found.")
    return {"id": str(e.id), "suite": e.suite, "summary": e.summary, "results": e.results, "model": e.model_config_label,
            "created_at": e.created_at.isoformat()}


@router.post("/admin/evals", dependencies=[feature_gate("evaluations")])
def run_evals(body: EvalIn, db: DB, t: TenantContext = require(Perm.AI_CONFIGURE)):
    job = jobs.enqueue(db, t.org_id, "run_evals", {"suites": body.suites, "user_id": str(t.user_id)},
                       title="Evaluation run", created_by=t.user_id, max_attempts=1)
    return {"job_id": str(job.id)}


@router.get("/platform/orgs")
def platform_orgs(db: DB, auth: Auth):
    """Operational oversight across tenants: counts and health only, never content."""
    if not auth.user.is_platform_admin:
        raise Forbidden("Platform administrators only.")
    since = utcnow() - timedelta(days=30)
    orgs = db.scalars(select(Organization).order_by(Organization.created_at.desc())).all()
    out = []
    for o in orgs:
        out.append({
            "id": str(o.id), "name": o.name, "plan": o.plan, "deleted": o.deleted_at is not None,
            "members": db.scalar(select(func.count()).select_from(Membership).where(Membership.org_id == o.id)),
            "runs_30d": db.scalar(select(func.count()).select_from(Run).where(Run.org_id == o.id, Run.started_at >= since)),
            "failed_runs_30d": db.scalar(select(func.count()).select_from(Run).where(Run.org_id == o.id, Run.started_at >= since, Run.status == "failed")),
            "cost_30d": round(float(db.scalar(select(func.coalesce(func.sum(Run.cost_usd), 0)).where(Run.org_id == o.id, Run.started_at >= since))), 4),
            "failed_jobs_30d": db.scalar(select(func.count()).select_from(Job).where(Job.org_id == o.id, Job.created_at >= since, Job.status == "failed")),
        })
    return {"organizations": out, "process": metrics.snapshot()}
