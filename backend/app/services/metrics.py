"""Workspace metrics queries for the Monitoring page. Every query is scoped by org_id.

Only counts, timings, costs and safe error codes are returned: never prompts, answers, query results or secrets.
"""

import re
import uuid
from datetime import datetime, timedelta

from sqlalchemy import case, extract, func, select
from sqlalchemy.orm import Session

from app.models import (
    Approval, AuditEvent, Automation, Connection, ConnectionHealthCheck, Document, Job, ModelCall, Run, ToolCall, User, utcnow,
)
from app.services import plans

RANGES = {"1h": timedelta(hours=1), "6h": timedelta(hours=6), "24h": timedelta(hours=24), "7d": timedelta(days=7),
          "30d": timedelta(days=30), "90d": timedelta(days=90)}
STALE_AFTER = timedelta(minutes=15)  # same threshold the worker uses to recover locked jobs


def parse_range(rng: str | None, days: int | None = None) -> tuple[str, timedelta]:
    if rng in RANGES:
        return rng, RANGES[rng]
    if days:
        d = min(max(days, 1), 90)
        return f"{d}d", timedelta(days=d)
    return "7d", RANGES["7d"]


def p(col, q: float):
    return func.percentile_cont(q).within_group(col)


def _i(v) -> int | None:
    return None if v is None else int(round(float(v)))


def _f(v, nd=4) -> float:
    return round(float(v or 0), nd)


def timeseries(db: Session, org_id: uuid.UUID, rng: str, delta: timedelta) -> dict:
    unit = "hour" if delta <= timedelta(hours=48) else "day"
    since = utcnow() - delta
    b = func.date_trunc(unit, Run.started_at).label("b")
    rows = db.execute(
        select(b, func.count(), func.sum(case((Run.status == "failed", 1), else_=0)), p(Run.latency_ms, 0.95),
               func.coalesce(func.sum(Run.cost_usd), 0), func.coalesce(func.sum(Run.tokens_in), 0),
               func.coalesce(func.sum(Run.tokens_out), 0))
        .where(Run.org_id == org_id, Run.started_at >= since).group_by(b).order_by(b)).all()
    by_bucket = {r[0]: r for r in rows}
    step = timedelta(hours=1) if unit == "hour" else timedelta(days=1)
    cur = since.replace(minute=0, second=0, microsecond=0) if unit == "hour" else since.replace(hour=0, minute=0, second=0, microsecond=0)
    points = []
    now = utcnow()
    while cur <= now:
        r = by_bucket.get(cur)
        points.append({"t": cur.isoformat(), "runs": r[1] if r else 0, "failed": int(r[2] or 0) if r else 0,
                       "p95_latency_ms": _i(r[3]) if r else None, "cost_usd": _f(r[4]) if r else 0,
                       "tokens_in": int(r[5]) if r else 0, "tokens_out": int(r[6]) if r else 0})
        cur += step
    return {"range": rng, "bucket": unit, "points": points}


_QUOTED = re.compile(r"""(['"`])[^'"`]{0,80}\1|\b\d+\b""")


def normalise_reason(msg: str) -> str:
    """Group policy messages by rule: drop quoted identifiers/literals and numbers so counts aggregate across queries."""
    return _QUOTED.sub("?", msg or "").strip()[:140] or "unspecified"


def errors_breakdown(db: Session, org_id: uuid.UUID, since: datetime) -> list[dict]:
    out: list[dict] = []
    for tool, code, n in db.execute(select(ToolCall.tool, ToolCall.error_code, func.count())
                                    .where(ToolCall.org_id == org_id, ToolCall.started_at >= since, ToolCall.error_code.isnot(None))
                                    .group_by(ToolCall.tool, ToolCall.error_code).order_by(func.count().desc()).limit(30)):
        out.append({"source": "tool", "tool": tool, "code": code, "count": n})
    err_col = func.substr(ModelCall.error, 1, 100).label("err")
    for prov, model, err, n in db.execute(select(ModelCall.provider, ModelCall.model, err_col, func.count())
                                          .where(ModelCall.org_id == org_id, ModelCall.created_at >= since, ModelCall.ok.is_(False))
                                          .group_by(ModelCall.provider, ModelCall.model, err_col)
                                          .order_by(func.count().desc()).limit(20)):
        out.append({"source": "model", "tool": f"{prov}:{model}", "code": err or "error", "count": n})
    for kind, n in db.execute(select(Job.kind, func.count()).where(Job.org_id == org_id, Job.created_at >= since, Job.status == "failed")
                              .group_by(Job.kind).order_by(func.count().desc()).limit(20)):
        out.append({"source": "job", "tool": kind, "code": "job_failed", "count": n})
    for intent, n in db.execute(select(Run.intent, func.count()).where(Run.org_id == org_id, Run.started_at >= since, Run.status == "failed")
                                .group_by(Run.intent).order_by(func.count().desc()).limit(20)):
        out.append({"source": "run", "tool": intent or "unknown", "code": "run_failed", "count": n})
    return sorted(out, key=lambda r: -r["count"])


def latency_breakdown(db: Session, org_id: uuid.UUID, since: datetime) -> dict:
    tools = db.execute(select(ToolCall.tool, func.count(), p(ToolCall.duration_ms, 0.5), p(ToolCall.duration_ms, 0.95),
                              func.sum(case((ToolCall.error_code.isnot(None), 1), else_=0)), func.coalesce(func.sum(ToolCall.retries), 0))
                       .where(ToolCall.org_id == org_id, ToolCall.started_at >= since, ToolCall.duration_ms.isnot(None))
                       .group_by(ToolCall.tool).order_by(func.count().desc())).all()
    intents = db.execute(select(Run.intent, func.count(), p(Run.latency_ms, 0.5), p(Run.latency_ms, 0.95), p(Run.ttft_ms, 0.95))
                         .where(Run.org_id == org_id, Run.started_at >= since, Run.latency_ms.isnot(None))
                         .group_by(Run.intent).order_by(func.count().desc())).all()
    return {
        "by_tool": [{"tool": t, "calls": n, "p50_ms": _i(a), "p95_ms": _i(b), "failures": int(f or 0), "retries": int(r)}
                    for t, n, a, b, f, r in tools],
        "by_intent": [{"intent": i or "unknown", "runs": n, "p50_ms": _i(a), "p95_ms": _i(b), "p95_ttft_ms": _i(c)}
                      for i, n, a, b, c in intents],
    }


def cost_breakdown(db: Session, org_id: uuid.UUID, since: datetime) -> dict:
    mrows = db.execute(select(ModelCall.provider, ModelCall.model, func.count(), func.sum(ModelCall.tokens_in), func.sum(ModelCall.tokens_out),
                              func.coalesce(func.sum(ModelCall.cost_usd), 0), p(ModelCall.latency_ms, 0.95),
                              func.sum(case((ModelCall.ok.is_(False), 1), else_=0)))
                       .where(ModelCall.org_id == org_id, ModelCall.created_at >= since)
                       .group_by(ModelCall.provider, ModelCall.model).order_by(func.sum(ModelCall.cost_usd).desc())).all()
    by_model = [{"provider": pr, "model": m, "calls": n, "tokens_in": int(ti or 0), "tokens_out": int(to or 0), "cost_usd": _f(c),
                 "p95_latency_ms": _i(l), "errors": int(e or 0)} for pr, m, n, ti, to, c, l, e in mrows]
    prov: dict[str, dict] = {}
    for r in by_model:
        d = prov.setdefault(r["provider"], {"provider": r["provider"], "calls": 0, "tokens_in": 0, "tokens_out": 0, "cost_usd": 0.0, "errors": 0})
        for k in ("calls", "tokens_in", "tokens_out", "errors"):
            d[k] += r[k]
        d["cost_usd"] = round(d["cost_usd"] + r["cost_usd"], 4)
    users = db.execute(select(User.email, func.count(Run.id), func.coalesce(func.sum(Run.cost_usd), 0),
                              func.coalesce(func.sum(Run.tokens_in + Run.tokens_out), 0))
                       .join(User, User.id == Run.user_id).where(Run.org_id == org_id, Run.started_at >= since)
                       .group_by(User.email).order_by(func.sum(Run.cost_usd).desc()).limit(10)).all()
    return {"by_model": by_model, "by_provider": sorted(prov.values(), key=lambda r: -r["cost_usd"]),
            "top_users": [{"user": e, "runs": n, "cost_usd": _f(c), "tokens": int(t)} for e, n, c, t in users]}


def top_runs(db: Session, org_id: uuid.UUID, since: datetime, order, n: int = 10) -> list[dict]:
    rows = db.execute(select(Run, User.email).join(User, User.id == Run.user_id, isouter=True)
                      .where(Run.org_id == org_id, Run.started_at >= since).order_by(order.desc().nulls_last()).limit(n)).all()
    return [run_row(r, email) for r, email in rows]


def run_row(r: Run, email: str | None) -> dict:
    return {"id": str(r.id), "kind": r.kind, "status": r.status, "intent": r.intent, "user": email, "request_id": r.request_id,
            "latency_ms": r.latency_ms, "ttft_ms": r.ttft_ms, "cost_usd": round(r.cost_usd, 5), "tokens_in": r.tokens_in,
            "tokens_out": r.tokens_out, "error": r.error, "started_at": r.started_at.isoformat()}


def policy_rejections(db: Session, org_id: uuid.UUID, since: datetime) -> dict:
    """Blocked queries by rule. Only the policy message is used (never query text or results)."""
    rows = db.execute(select(ToolCall.output["policy_rejections"]).where(
        ToolCall.org_id == org_id, ToolCall.started_at >= since, ToolCall.tool == "sql",
        func.jsonb_array_length(ToolCall.output["policy_rejections"]) > 0)
        .limit(5000)).all()
    by: dict[str, int] = {}
    total = 0
    for (lst,) in rows:
        for msg in lst or []:
            total += 1
            k = normalise_reason(str(msg))
            by[k] = by.get(k, 0) + 1
    manual = db.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.org_id == org_id, AuditEvent.action == "query.rejected",
                                                                          AuditEvent.created_at >= since)) or 0
    return {"ai_generated": total, "manual": manual, "total": total + manual, "runs_affected": len(rows),
            "by_reason": [{"reason": k, "count": v} for k, v in sorted(by.items(), key=lambda kv: -kv[1])[:15]]}


def job_health(db: Session, org_id: uuid.UUID, since: datetime) -> dict:
    now = utcnow()
    counts = dict(db.execute(select(Job.status, func.count()).where(Job.org_id == org_id, Job.created_at >= since).group_by(Job.status)).all())
    live = dict(db.execute(select(Job.status, func.count()).where(Job.org_id == org_id, Job.status.in_(["queued", "running"]))
                           .group_by(Job.status)).all())
    oldest = db.scalar(select(func.min(Job.run_after)).where(Job.org_id == org_id, Job.status == "queued", Job.run_after <= now))
    stale = db.scalar(select(func.count()).select_from(Job).where(Job.org_id == org_id, Job.status == "running",
                                                                 Job.locked_at < now - STALE_AFTER)) or 0
    retried = db.scalar(select(func.count()).select_from(Job).where(Job.org_id == org_id, Job.created_at >= since, Job.attempts > 1)) or 0
    by_kind = db.execute(select(Job.kind, func.count(), func.sum(case((Job.status == "failed", 1), else_=0)),
                                func.avg(extract("epoch", Job.finished_at - Job.started_at)))
                         .where(Job.org_id == org_id, Job.created_at >= since).group_by(Job.kind).order_by(func.count().desc())).all()
    return {"queued": live.get("queued", 0), "running": live.get("running", 0), "failed": counts.get("failed", 0),
            "succeeded": counts.get("succeeded", 0), "cancelled": counts.get("cancelled", 0), "retried": retried, "stale_locks": stale,
            "oldest_queued_age_s": int((now - oldest).total_seconds()) if oldest else 0, "by_status": counts,
            "by_kind": [{"kind": k, "total": n, "failed": int(f or 0), "avg_s": round(float(a), 1) if a is not None else None}
                        for k, n, f, a in by_kind]}


def connector_health(db: Session, org_id: uuid.UUID) -> list[dict]:
    day = utcnow() - timedelta(hours=24)
    conns = db.scalars(select(Connection).where(Connection.org_id == org_id).order_by(Connection.name)).all()
    out = []
    for c in conns:
        last = db.scalar(select(ConnectionHealthCheck).where(ConnectionHealthCheck.connection_id == c.id, ConnectionHealthCheck.org_id == org_id)
                         .order_by(ConnectionHealthCheck.id.desc()).limit(1))
        checks, fails = db.execute(select(func.count(), func.sum(case((ConnectionHealthCheck.ok.is_(False), 1), else_=0)))
                                   .where(ConnectionHealthCheck.connection_id == c.id, ConnectionHealthCheck.checked_at >= day)).one()
        out.append({"id": str(c.id), "name": c.name, "kind": c.kind, "status": c.status, "health": c.health,
                    "message": c.health_message, "last_checked_at": c.last_checked_at.isoformat() if c.last_checked_at else None,
                    "last_latency_ms": last.latency_ms if last else None, "checks_24h": checks, "failures_24h": int(fails or 0),
                    "failing": c.health == "error"})
    return out


def document_stats(db: Session, org_id: uuid.UUID, since: datetime) -> dict:
    cur = dict(db.execute(select(Document.status, func.count()).where(Document.org_id == org_id, Document.is_current)
                          .group_by(Document.status)).all())
    avg = db.scalar(select(func.avg(extract("epoch", Document.indexed_at - Document.created_at)))
                    .where(Document.org_id == org_id, Document.indexed_at.isnot(None), Document.created_at >= since))
    recent_failed = db.scalar(select(func.count()).select_from(Document).where(Document.org_id == org_id, Document.status == "failed",
                                                                               Document.created_at >= since)) or 0
    return {"by_status": cur, "indexed": cur.get("indexed", 0), "failed": cur.get("failed", 0), "recent_failed": recent_failed,
            "avg_index_s": round(float(avg), 1) if avg is not None else None}


def automation_stats(db: Session, org_id: uuid.UUID, since: datetime) -> dict:
    status = dict(db.execute(select(Automation.status, func.count()).where(Automation.org_id == org_id).group_by(Automation.status)).all())
    runs = dict(db.execute(select(Job.status, func.count()).where(Job.org_id == org_id, Job.kind == "run_automation", Job.created_at >= since)
                           .group_by(Job.status)).all())
    done = runs.get("succeeded", 0) + runs.get("failed", 0)
    return {"by_status": status, "runs": runs, "success_rate": round(runs.get("succeeded", 0) / done, 4) if done else None}


def approval_stats(db: Session, org_id: uuid.UUID, since: datetime) -> dict:
    now = utcnow()
    by = dict(db.execute(select(Approval.status, func.count()).where(Approval.org_id == org_id, Approval.created_at >= since)
                         .group_by(Approval.status)).all())
    pending = db.scalar(select(func.count()).select_from(Approval).where(Approval.org_id == org_id, Approval.status == "pending",
                                                                         Approval.expires_at > now)) or 0
    overdue = db.scalar(select(func.count()).select_from(Approval).where(Approval.org_id == org_id, Approval.status == "pending",
                                                                         Approval.expires_at <= now)) or 0
    oldest = db.scalar(select(func.min(Approval.created_at)).where(Approval.org_id == org_id, Approval.status == "pending"))
    return {"pending": pending, "expired": by.get("expired", 0) + overdue, "by_status": by,
            "oldest_pending_age_s": int((now - oldest).total_seconds()) if oldest else 0}


def quota_view(db: Session, org) -> list[dict]:
    limits, usage = plans.limits_for(org), plans.current_usage(db, org)
    return [{"metric": k, "used": usage.get(k, 0), "limit": lim, "pct": round(min(usage.get(k, 0) / lim, 9.99) * 100, 1) if lim else None}
            for k, lim in limits.items()]
