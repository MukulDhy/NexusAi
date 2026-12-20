"""Monitoring, troubleshooting and system health.

Workspace endpoints (/v1/admin/...) need audit.view and are scoped to the caller's organisation. Platform endpoints
(/v1/platform/...) and /metrics expose process-wide data and need a platform administrator (or the metrics token).
Responses carry counts, timings, costs and safe error codes only: never answers, query results or secrets.
"""

import hmac
import re
import uuid
from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import PlainTextResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import DB, Auth, TenantContext, get_auth, get_owned, require
from app.api.errors import Forbidden, NotFound
from app.config import get_settings
from app.db import get_engine
from app.features import is_enabled
from app.models import (
    AuditEvent, Connection, ConnectionHealthCheck, Job, Message, ModelCall, Organization, PlatformSetting, Run, ToolCall, User, utcnow,
)
from app.observability import log_buffer, metrics, redact_pii
from app.security.rbac import Perm
from app.services import metrics as m
from app.services.health import run_checks
from app.services.jobs import HEARTBEAT_PREFIX

router = APIRouter(prefix="/v1", tags=["diagnostics"])
root_router = APIRouter(tags=["diagnostics"])


# ---------------------------------------------------------------- workspace metrics


@router.get("/admin/metrics/timeseries")
def metrics_timeseries(db: DB, t: TenantContext = require(Perm.AUDIT_VIEW), range: str = "7d"):
    rng, delta = m.parse_range(range)
    return m.timeseries(db, t.org_id, rng, delta)


@router.get("/admin/metrics/breakdowns")
def metrics_breakdowns(db: DB, t: TenantContext = require(Perm.AUDIT_VIEW), range: str = "7d"):
    rng, delta = m.parse_range(range)
    since = utcnow() - delta
    return {
        "range": rng,
        "errors": m.errors_breakdown(db, t.org_id, since),
        "latency": m.latency_breakdown(db, t.org_id, since),
        "cost": m.cost_breakdown(db, t.org_id, since),
        "slowest_runs": m.top_runs(db, t.org_id, since, Run.latency_ms),
        "expensive_runs": m.top_runs(db, t.org_id, since, Run.cost_usd),
        "policy": m.policy_rejections(db, t.org_id, since),
    }


@router.get("/admin/metrics/operations")
def metrics_operations(db: DB, t: TenantContext = require(Perm.AUDIT_VIEW), range: str = "7d"):
    from app.api.routers.audit_logs import auth_events

    rng, delta = m.parse_range(range)
    since = utcnow() - delta
    return {
        "range": rng,
        "jobs": m.job_health(db, t.org_id, since),
        "connectors": m.connector_health(db, t.org_id),
        "documents": m.document_stats(db, t.org_id, since),
        "automations": m.automation_stats(db, t.org_id, since),
        "approvals": m.approval_stats(db, t.org_id, since),
        "quota": m.quota_view(db, t.org),
        "plan": t.org.plan,
        # auth events are audit data: only shown when the audit log feature is on for this workspace
        "auth": auth_events(db, t.org_id, since) if is_enabled(db, t.org, "audit_log") else None,
    }


@router.get("/admin/health")
def workspace_health(db: DB, t: TenantContext = require(Perm.AUDIT_VIEW)):
    return run_checks(db, t.org_id, platform=bool(t.user.is_platform_admin))


@router.get("/admin/connections/{conn_id}/health-history")
def connection_health_history(conn_id: uuid.UUID, db: DB, t: TenantContext = require(Perm.AUDIT_VIEW), limit: int = 50):
    c = get_owned(db, Connection, conn_id, t)
    rows = db.scalars(select(ConnectionHealthCheck).where(ConnectionHealthCheck.connection_id == c.id, ConnectionHealthCheck.org_id == t.org_id)
                      .order_by(ConnectionHealthCheck.id.desc()).limit(min(max(limit, 1), 200))).all()
    return {"connection": {"id": str(c.id), "name": c.name, "kind": c.kind, "health": c.health, "message": c.health_message},
            "checks": [{"ok": r.ok, "latency_ms": r.latency_ms, "message": r.message, "source": r.source, "checked_at": r.checked_at.isoformat()}
                       for r in rows]}


# ---------------------------------------------------------------- runs and traces


@router.get("/admin/runs")
def runs(db: DB, t: TenantContext = require(Perm.AUDIT_VIEW), status: str | None = None, intent: str | None = None,
         user: str | None = None, kind: str | None = None, q: str | None = Query(None, max_length=80), min_latency_ms: int | None = None,
         sort: str = "recent", range: str | None = None, limit: int = 200):
    q_ = select(Run, User.email).join(User, User.id == Run.user_id, isouter=True).where(Run.org_id == t.org_id)
    if range:
        q_ = q_.where(Run.started_at >= utcnow() - m.parse_range(range)[1])
    if status:
        q_ = q_.where(Run.status == status)
    if intent:
        q_ = q_.where(Run.intent == intent)
    if kind:
        q_ = q_.where(Run.kind == kind)
    if user:
        q_ = q_.where(User.email.icontains(user, autoescape=True))
    if min_latency_ms:
        q_ = q_.where(Run.latency_ms >= min_latency_ms)
    if q:
        q = q.strip()
        try:
            q_ = q_.where((Run.id == uuid.UUID(q)) | (Run.request_id == q))
        except ValueError:
            q_ = q_.where(Run.request_id == q)
    order = {"slowest": Run.latency_ms.desc().nulls_last(), "expensive": Run.cost_usd.desc()}.get(sort, Run.started_at.desc())
    return [m.run_row(r, email) for r, email in db.execute(q_.order_by(order).limit(min(max(limit, 1), 500))).all()]


def _timeline(db: Session, t: TenantContext, r: Run) -> dict:
    """Full trace of one run, in the order things happened. Offsets are ms since the run started."""
    tools = db.scalars(select(ToolCall).where(ToolCall.run_id == r.id, ToolCall.org_id == t.org_id).order_by(ToolCall.started_at)).all()
    calls = db.scalars(select(ModelCall).where(ModelCall.run_id == r.id, ModelCall.org_id == t.org_id).order_by(ModelCall.created_at)).all()
    msg = db.scalar(select(Message).where(Message.run_id == r.id, Message.org_id == t.org_id, Message.role == "assistant").limit(1))
    payload = (msg.payload if msg else None) or {}

    def off(ts):
        return int((ts - r.started_at).total_seconds() * 1000)

    events = []
    for c in tools:
        inp, out = dict(c.input or {}), dict(c.output or {})
        events.append({"kind": "tool", "offset_ms": off(c.started_at), "tool": c.tool, "label": c.label, "status": c.status,
                       "duration_ms": c.duration_ms, "error_code": c.error_code, "error": redact_pii(c.error) if c.error else None,
                       "retries": c.retries, "input": inp, "output": out, "query": out.get("sql") or None,
                       "started_at": c.started_at.isoformat()})
    for c in calls:
        start = c.created_at - timedelta(milliseconds=c.latency_ms or 0)
        events.append({"kind": "model", "offset_ms": off(start), "task": c.task, "provider": c.provider, "model": c.model,
                       "prompt_version": c.prompt_version, "tokens_in": c.tokens_in, "tokens_out": c.tokens_out,
                       "cost_usd": c.cost_usd, "duration_ms": c.latency_ms, "status": "ok" if c.ok else "failed",
                       "error": redact_pii(c.error) if c.error else None, "started_at": start.isoformat()})
    events.sort(key=lambda e: e["offset_ms"])
    return {
        "run": {"id": str(r.id), "kind": r.kind, "status": r.status, "intent": r.intent, "error": redact_pii(r.error) if r.error else None,
                "request_id": r.request_id, "latency_ms": r.latency_ms, "ttft_ms": r.ttft_ms, "cost_usd": r.cost_usd,
                "tokens_in": r.tokens_in, "tokens_out": r.tokens_out, "conversation_id": str(r.conversation_id) if r.conversation_id else None,
                "started_at": r.started_at.isoformat(), "finished_at": r.finished_at.isoformat() if r.finished_at else None},
        "plan": next((s for s in payload.get("steps", []) if s.get("id") == "plan"), None),
        "steps": payload.get("steps", []),
        "verification": payload.get("verification") or {},
        "limitations": payload.get("limitations", []),
        "events": events,
        # kept for the earlier trace view
        "tool_calls": [e for e in events if e["kind"] == "tool"], "model_calls": [e for e in events if e["kind"] == "model"],
    }


@router.get("/admin/runs/{run_id}")
def trace(run_id: uuid.UUID, db: DB, t: TenantContext = require(Perm.AUDIT_VIEW)):
    r = get_owned(db, Run, run_id, t)
    out = _timeline(db, t, r)
    out["related"] = _related(db, t, r.request_id)
    out["user"] = db.scalar(select(User.email).where(User.id == r.user_id)) if r.user_id else None
    return out


_SECRET_KEY = re.compile(r"(?i)password|secret|token|api[_-]?key|authorization|cookie")


def scrub(v, depth=0):
    """Recursively redact strings and drop secret-looking keys; bounded so a bundle stays small."""
    if depth > 6:
        return None
    if isinstance(v, str):
        return redact_pii(v)[:4000]
    if isinstance(v, dict):
        return {k: ("[REDACTED]" if _SECRET_KEY.search(str(k)) else scrub(x, depth + 1)) for k, x in list(v.items())[:60]}
    if isinstance(v, (list, tuple)):
        return [scrub(x, depth + 1) for x in v[:60]]
    return v


@router.get("/admin/runs/{run_id}/bundle")
def debug_bundle(run_id: uuid.UUID, db: DB, t: TenantContext = require(Perm.AUDIT_VIEW)):
    """Sanitised JSON for support/engineering: structure, timings, codes and SQL text; no answers, result rows, emails or secrets."""
    r = get_owned(db, Run, run_id, t)
    tl = _timeline(db, t, r)
    events = []
    for e in tl["events"]:
        e = {k: v for k, v in e.items() if k not in ("started_at", "label")}  # labels embed the user's question
        if e["kind"] == "tool":
            inp = dict(e.get("input") or {})
            if "question" in inp:
                inp["question_chars"] = len(str(inp.pop("question")))
            if "query" in inp:
                inp["query_chars"] = len(str(inp.pop("query")))
            e["input"] = inp
            e["output"] = {k: v for k, v in (e.get("output") or {}).items() if k not in ("rows", "data", "text")}
        events.append(e)
    related = _related(db, t, r.request_id)
    bundle = {
        "schema": "nexusai.debug-bundle/1", "generated_at": utcnow().isoformat(), "run": tl["run"], "plan": tl["plan"],
        "steps": [{k: v for k, v in s.items() if k in ("id", "status", "duration_ms")} for s in tl["steps"]], "verification": tl["verification"],
        "events": events,
        "related": {"audit": [{"action": a["action"], "outcome": a["outcome"], "at": a["created_at"]} for a in related["audit"]],
                    "jobs": [{"id": j["id"], "kind": j["kind"], "status": j["status"], "error": j["error"]} for j in related["jobs"]]},
    }
    bundle["run"].pop("conversation_id", None)
    return scrub(bundle)


# ---------------------------------------------------------------- request-id lookup


def _related(db: Session, t: TenantContext, request_id: str) -> dict:
    """Everything in this workspace tied to one request id."""
    if not request_id:
        return {"runs": [], "jobs": [], "audit": []}
    runs_ = db.scalars(select(Run).where(Run.org_id == t.org_id, Run.request_id == request_id).order_by(Run.started_at).limit(20)).all()
    jobs_ = db.scalars(select(Job).where(Job.org_id == t.org_id, Job.request_id == request_id).order_by(Job.created_at).limit(20)).all()
    audit_rows = []
    if is_enabled(db, t.org, "audit_log"):
        audit_rows = db.scalars(select(AuditEvent).where(AuditEvent.org_id == t.org_id, AuditEvent.request_id == request_id)
                                .order_by(AuditEvent.id).limit(50)).all()
    return {
        "runs": [{"id": str(r.id), "kind": r.kind, "status": r.status, "intent": r.intent, "started_at": r.started_at.isoformat()} for r in runs_],
        "jobs": [{"id": str(j.id), "kind": j.kind, "title": j.title, "status": j.status, "error": j.error,
                  "created_at": j.created_at.isoformat()} for j in jobs_],
        "audit": [{"id": a.id, "action": a.action, "outcome": a.outcome, "actor_email": a.actor_email, "resource_type": a.resource_type,
                   "resource_id": a.resource_id, "created_at": a.created_at.isoformat()} for a in audit_rows],
    }


@router.get("/admin/lookup")
def lookup(db: DB, t: TenantContext = require(Perm.AUDIT_VIEW), q: str = Query(..., min_length=3, max_length=64)):
    """Find a request id (the 'Reference' shown with an error, or an X-Request-ID header) and what it touched.
    A run or job id is accepted too and resolved to its request id."""
    q = q.strip()
    rid = q
    try:
        uid = uuid.UUID(q)
        found = db.scalar(select(Run.request_id).where(Run.id == uid, Run.org_id == t.org_id)) \
            or db.scalar(select(Job.request_id).where(Job.id == uid, Job.org_id == t.org_id))
        rid = found or ""
        if not found:
            run_ = db.scalar(select(Run).where(Run.id == uid, Run.org_id == t.org_id))
            job_ = db.scalar(select(Job).where(Job.id == uid, Job.org_id == t.org_id))
            if run_ or job_:
                return {"query": q, "request_id": "", "note": "Found, but it has no recorded request id (created before request ids were stored).",
                        "runs": [{"id": str(run_.id), "kind": run_.kind, "status": run_.status, "intent": run_.intent,
                                  "started_at": run_.started_at.isoformat()}] if run_ else [],
                        "jobs": [{"id": str(job_.id), "kind": job_.kind, "title": job_.title, "status": job_.status, "error": job_.error,
                                  "created_at": job_.created_at.isoformat()}] if job_ else [], "audit": [], "logs": []}
    except ValueError:
        pass
    res = _related(db, t, rid)
    logs = log_buffer.query(request_id=rid, limit=100) if (rid and t.user.is_platform_admin) else []
    return {"query": q, "request_id": rid, **res, "logs": logs, "logs_available": bool(t.user.is_platform_admin)}


# ---------------------------------------------------------------- platform (all workspaces)


def platform_admin(auth: Auth) -> Auth:
    if not auth.user.is_platform_admin:
        raise Forbidden("Platform administrators only.")
    return auth


PlatformAdmin = Annotated[Auth, Depends(platform_admin)]


def _pool_state() -> dict:
    pool = get_engine().pool
    try:
        return {"size": pool.size(), "checked_out": pool.checkedout(), "overflow": pool.overflow(), "checked_in": pool.checkedin(),
                "max_overflow": getattr(pool, "_max_overflow", None)}
    except AttributeError:
        return {"status": pool.status()}


def _platform_jobs(db: Session) -> dict:
    now = utcnow()
    counts = dict(db.execute(select(Job.status, func.count()).where(Job.created_at >= now - timedelta(hours=24)).group_by(Job.status)).all())
    live = dict(db.execute(select(Job.status, func.count()).where(Job.status.in_(["queued", "running"])).group_by(Job.status)).all())
    oldest = db.scalar(select(func.min(Job.run_after)).where(Job.status == "queued", Job.run_after <= now))
    stale = db.scalar(select(func.count()).select_from(Job).where(Job.status == "running", Job.locked_at < now - m.STALE_AFTER)) or 0
    return {"queued": live.get("queued", 0), "running": live.get("running", 0), "failed_24h": counts.get("failed", 0),
            "succeeded_24h": counts.get("succeeded", 0), "stale_locks": stale,
            "oldest_queued_age_s": int((now - oldest).total_seconds()) if oldest else 0}


def _workers(db: Session) -> list[dict]:
    now = utcnow()
    rows = db.scalars(select(PlatformSetting).where(PlatformSetting.key.like(HEARTBEAT_PREFIX + "%")).order_by(PlatformSetting.updated_at.desc())).all()
    return [{"worker": (r.value or {}).get("worker"), "last_seen_at": r.updated_at.isoformat(), "alive": now - r.updated_at <= timedelta(seconds=60),
             "last_job_at": (r.value or {}).get("last_job_at")} for r in rows]


@router.get("/platform/system")
def platform_system(db: DB, auth: PlatformAdmin):
    day = utcnow() - timedelta(hours=24)
    failed_logins = db.scalar(select(func.count()).select_from(AuditEvent).where(
        AuditEvent.action == "auth.login", AuditEvent.outcome == "denied", AuditEvent.created_at >= day)) or 0
    lockouts = db.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.action == "auth.account_locked", AuditEvent.created_at >= day)) or 0
    return {"process": metrics.snapshot(), "route_groups": metrics.groups()[:25], "db_pool": _pool_state(), "jobs": _platform_jobs(db),
            "workers": _workers(db), "logs": {"buffered": len(log_buffer.records), "capacity": log_buffer.records.maxlen,
                                              "by_level": dict(log_buffer.level_counts)},
            "auth_24h": {"failed_logins": failed_logins, "lockouts": lockouts},
            "health": run_checks(db, None, platform=True)}


@router.get("/platform/logs")
def platform_logs(auth: PlatformAdmin, level: str = "", q: str = Query("", max_length=200), request_id: str = Query("", max_length=64),
                  logger: str = Query("", max_length=80), limit: int = 200):
    """Recent server log lines from this API process's ring buffer (newest first). Redacted before storage."""
    return {"lines": log_buffer.query(level=level, q=q, request_id=request_id, logger=logger, limit=limit),
            "buffered": len(log_buffer.records), "capacity": log_buffer.records.maxlen,
            "note": "Lines from this API process only; a separately run worker logs to its own output."}


@router.get("/platform/lookup")
def platform_lookup(db: DB, auth: PlatformAdmin, q: str = Query(..., min_length=3, max_length=64)):
    """Cross-workspace request-id lookup: which workspaces and records a request touched, plus its log lines. No content."""
    q = q.strip()
    names = lambda ids: {str(o.id): o.name for o in db.scalars(select(Organization).where(Organization.id.in_(ids)))} if ids else {}  # noqa: E731
    runs_ = db.scalars(select(Run).where(Run.request_id == q).limit(50)).all()
    jobs_ = db.scalars(select(Job).where(Job.request_id == q).limit(50)).all()
    audit_ = db.scalars(select(AuditEvent).where(AuditEvent.request_id == q).order_by(AuditEvent.id).limit(100)).all()
    orgs = names({x.org_id for x in [*runs_, *jobs_, *audit_] if x.org_id})
    org = lambda x: {"org_id": str(x.org_id) if x.org_id else None, "org": orgs.get(str(x.org_id))}  # noqa: E731
    return {"query": q,
            "runs": [{"id": str(r.id), "kind": r.kind, "status": r.status, **org(r)} for r in runs_],
            "jobs": [{"id": str(j.id), "kind": j.kind, "status": j.status, "error": j.error, **org(j)} for j in jobs_],
            "audit": [{"id": a.id, "action": a.action, "outcome": a.outcome, "created_at": a.created_at.isoformat(), **org(a)} for a in audit_],
            "logs": log_buffer.query(request_id=q, limit=100)}


# ---------------------------------------------------------------- Prometheus


def _esc(v) -> str:
    return str(v).replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")


@root_router.get("/metrics", include_in_schema=False)
def prometheus(request: Request, db: DB):
    """Prometheus text format. 404 unless NEXUS_METRICS_ENABLED; then a bearer token (NEXUS_METRICS_TOKEN) or a platform admin."""
    s = get_settings()
    if not s.metrics_enabled:
        raise NotFound("Not found.")
    given = request.headers.get("authorization", "")[7:] if request.headers.get("authorization", "").lower().startswith("bearer ") else ""
    if s.metrics_token and given and hmac.compare_digest(given.encode(), s.metrics_token.encode()):
        pass
    else:
        auth = get_auth(request, db)  # raises 401 without a valid session
        if not auth.user.is_platform_admin:
            raise Forbidden("Platform administrators only.")
    snap = metrics.snapshot()
    lines = [
        "# TYPE nexus_uptime_seconds gauge", f"nexus_uptime_seconds {snap['uptime_s']}",
        "# TYPE nexus_http_requests_total counter",
    ]
    for g in metrics.groups():
        for cls, n in metrics.group_counts[g["group"]].items():
            lines.append(f'nexus_http_requests_total{{group="{_esc(g["group"])}",status_class="{cls}"}} {n}')
    lines.append("# TYPE nexus_http_request_duration_ms gauge")
    for g in metrics.groups():
        for qn, key in (("0.5", "p50_ms"), ("0.95", "p95_ms")):
            if g[key] is not None:
                lines.append(f'nexus_http_request_duration_ms{{group="{_esc(g["group"])}",quantile="{qn}"}} {g[key]}')
    pool = _pool_state()
    lines.append("# TYPE nexus_db_pool_connections gauge")
    for k in ("size", "checked_out", "overflow", "checked_in"):
        if k in pool:
            lines.append(f'nexus_db_pool_connections{{state="{k}"}} {pool[k]}')
    j = _platform_jobs(db)
    lines.append("# TYPE nexus_jobs gauge")
    for k in ("queued", "running", "stale_locks"):
        lines.append(f'nexus_jobs{{state="{k}"}} {j[k]}')
    lines.append("# TYPE nexus_job_oldest_queued_age_seconds gauge")
    lines.append(f"nexus_job_oldest_queued_age_seconds {j['oldest_queued_age_s']}")
    lines.append("# TYPE nexus_workers_alive gauge")
    lines.append(f"nexus_workers_alive {sum(1 for w in _workers(db) if w['alive'])}")
    lines.append("# TYPE nexus_log_records_total counter")
    for lvl, n in log_buffer.level_counts.items():
        lines.append(f'nexus_log_records_total{{level="{_esc(lvl)}"}} {n}')
    return PlainTextResponse("\n".join(lines) + "\n", media_type="text/plain; version=0.0.4")
