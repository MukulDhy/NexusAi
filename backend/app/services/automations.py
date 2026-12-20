"""Scheduled automations: recurring reports and metric alerts.

- Activation requires an approved Approval (external effects, recurring cost).
- The scheduler enqueues each occurrence with an idempotency key (automation id + scheduled
  time), so overlapping schedulers or restarts can never run the same occurrence twice.
"""

from __future__ import annotations

import datetime as dt
import uuid

from croniter import croniter
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import session_scope
from app.features import is_enabled
from app.models import Automation, Connection, Membership, Notification, Organization, Report, User, utcnow
from app.services import jobs
from app.services.audit import audit
from app.services.mailer import queue_email


def next_run(cron: str, after: dt.datetime | None = None) -> dt.datetime:
    base = after or utcnow()
    return croniter(cron, base).get_next(dt.datetime).replace(tzinfo=dt.timezone.utc)


def validate_cron(cron: str) -> None:
    if not croniter.is_valid(cron):
        raise ValueError("Invalid schedule. Use a cron expression such as '0 9 * * 1' (Mondays 09:00 UTC).")
    # Look across a few days of occurrences: the first two can be far apart ("*/30 9 * * *" at 09:10) while
    # later ones are 30 minutes apart.
    times = croniter(cron, dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc))
    prev = times.get_next(dt.datetime)
    for _ in range(200):
        nxt = times.get_next(dt.datetime)
        if (nxt - prev) < dt.timedelta(hours=1):
            raise ValueError("Schedules may run at most once per hour.")
        prev = nxt


def schedule_due(db: Session) -> int:
    now = utcnow()
    due = db.scalars(select(Automation).where(Automation.status == "active", Automation.next_run_at <= now)
                     .with_for_update(skip_locked=True)).all()
    for a in due:
        occurrence = a.next_run_at
        jobs.enqueue(db, a.org_id, "run_automation", {"automation_id": str(a.id), "occurrence": occurrence.isoformat()},
                     title=f"Automation: {a.name}", created_by=a.created_by,
                     idempotency_key=f"auto:{a.id}:{occurrence.isoformat()}")
        a.next_run_at = next_run(a.schedule, max(now, occurrence))
    # Daily data-retention sweep per org (idempotent per day)
    today = now.date().isoformat()
    for org_id in db.scalars(select(Organization.id)):  # includes deleted orgs: the sweep purges them after 7 days
        jobs.enqueue(db, org_id, "retention_sweep", {}, title="Data retention sweep",
                     idempotency_key=f"retention:{org_id}:{today}")
    return len(due)


def notify(db: Session, a: Automation, title: str, body: str, link: str) -> None:
    members = {str(m.user_id): m for m in db.scalars(select(Membership).where(Membership.org_id == a.org_id))}
    for uid in a.recipients:
        if uid not in members:
            continue  # recipients must still be members
        db.add(Notification(org_id=a.org_id, user_id=uuid.UUID(uid), title=title[:200], body=body, link=link))
        if a.notify_email:
            user = db.get(User, uuid.UUID(uid))
            queue_email(db, user.email, f"[NexusAI] {title}", f"{body}\n\nOpen: {link}", org_id=a.org_id)


@jobs.handler("run_automation")
def run_automation(ctx: jobs.JobContext) -> dict:
    from app.ai.sql_agent import execute_saved_sql
    from app.config import get_settings

    aid = uuid.UUID(ctx.payload["automation_id"])
    app_url = get_settings().public_app_url
    with session_scope() as db:
        a = db.get(Automation, aid)
        if not a or a.status != "active":
            return {"skipped": "automation not active"}
        org = db.get(Organization, a.org_id)
        if not org or org.deleted_at:
            return {"skipped": "workspace deleted"}
        if not is_enabled(db, org, "automations"):
            return {"skipped": "automations are disabled for this workspace"}
        a.last_run_at = utcnow()
        if a.kind == "report":
            rep = Report(org_id=a.org_id, title=f"{a.name} — {utcnow().date().isoformat()}", kind=a.config.get("kind", "custom"),
                         prompt=a.config.get("prompt", ""), status="generating", created_by=a.created_by, visibility="org")
            db.add(rep)
            db.flush()
            job = jobs.enqueue(db, a.org_id, "generate_report", {"report_id": str(rep.id)}, title=f"Report: {rep.title}",
                               created_by=a.created_by, idempotency_key=f"autoreport:{aid}:{ctx.payload['occurrence']}")
            rep.job_id = job.id
            notify(db, a, f"Scheduled report started: {a.name}", "A new report is being generated.", f"{app_url}/app/reports/{rep.id}")
            a.last_status = "ok"
            audit(db, "automation.executed", org_id=a.org_id, resource_type="automation", resource_id=a.id,
                  details={"kind": a.kind, "report_id": str(rep.id), "occurrence": ctx.payload["occurrence"]})
            return {"report_id": str(rep.id)}
        if a.kind == "metric_alert":
            cfg = a.config
            conn = db.get(Connection, uuid.UUID(cfg["connection_id"]))
            if not conn or conn.org_id != a.org_id or conn.status != "active":
                a.last_status = "failed"
                raise ValueError("The alert's data source is unavailable.")
            res = execute_saved_sql(conn, db, cfg["sql"])
            if not res["rows"]:
                a.last_status = "ok"
                return {"value": None, "breached": False}
            col = cfg.get("column") or res["columns"][-1]
            value = res["rows"][0][res["columns"].index(col)]
            thr = float(cfg["threshold"])
            try:
                num = float(value) if value is not None else None
            except (TypeError, ValueError):
                a.last_status = "failed"
                raise ValueError(f"The alert column '{col}' did not return a number.") from None
            breached = num is not None and ((cfg.get("comparison") == "below" and num < thr) or
                                            (cfg.get("comparison", "above") == "above" and num > thr))
            if breached:
                notify(db, a, f"Alert: {a.name}", f"{col} is {value} ({cfg.get('comparison', 'above')} threshold {thr}).",
                       f"{app_url}/app/automations")
            a.last_status = "breached" if breached else "ok"
            audit(db, "automation.executed", org_id=a.org_id, resource_type="automation", resource_id=a.id,
                  details={"kind": a.kind, "value": value, "breached": breached, "occurrence": ctx.payload["occurrence"]})
            return {"value": value, "breached": breached}
    return {}
