"""Scheduled automations: recurring reports and metric alerts (activation needs approval)."""

import uuid
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.api.deps import DB, Tenant, get_owned, require, TenantContext
from app.features import feature_gate
from app.api.errors import AppError
from app.connectors.base import ConnectorError
from app.connectors.sql_safety import SQLPolicyError
from app.ai.sql_agent import execute_saved_sql
from app.models import Approval, Automation, Connection, Job, Membership, utcnow
from app.security.rbac import Perm
from app.services import jobs
from app.services.approvals import create_approval
from app.services.audit import audit
from app.services.automations import next_run, validate_cron
from app.services.plans import check_quota

router = APIRouter(prefix="/v1/automations", tags=["automations"], dependencies=[feature_gate("automations")])


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class AutomationIn(Strict):
    name: str = Field(min_length=2, max_length=160)
    kind: Literal["report", "metric_alert"]
    schedule: str = Field(min_length=9, max_length=64)
    config: dict
    recipients: list[uuid.UUID] = Field(default_factory=list, max_length=50)
    notify_email: bool = False


class AutomationUpdate(Strict):
    name: str | None = Field(default=None, min_length=2, max_length=160)
    schedule: str | None = None
    config: dict | None = None
    recipients: list[uuid.UUID] | None = None
    notify_email: bool | None = None


def auto_out(a: Automation) -> dict:
    return {"id": str(a.id), "name": a.name, "kind": a.kind, "schedule": a.schedule, "config": a.config,
            "recipients": a.recipients, "notify_email": a.notify_email, "status": a.status,
            "approval_id": str(a.approval_id) if a.approval_id else None,
            "next_run_at": a.next_run_at.isoformat() if a.next_run_at else None,
            "last_run_at": a.last_run_at.isoformat() if a.last_run_at else None, "last_status": a.last_status,
            "created_at": a.created_at.isoformat()}


def _validate(db, t: Tenant, kind: str, config: dict, recipients: list[uuid.UUID], schedule: str) -> dict:
    try:
        validate_cron(schedule)
    except ValueError as e:
        raise AppError(str(e), code="invalid_schedule", status=422)
    members = {m for m in db.scalars(select(Membership.user_id).where(Membership.org_id == t.org_id))}
    if any(r not in members for r in recipients):
        raise AppError("Recipients must be members of this workspace.", code="invalid_recipients", status=422)
    if kind == "report":
        prompt = str(config.get("prompt", "")).strip()
        if len(prompt) < 10:
            raise AppError("Describe the report this automation should generate.", code="invalid_input", status=422)
        return {"prompt": prompt[:4000], "kind": str(config.get("kind", "custom"))[:32]}
    try:
        conn = get_owned(db, Connection, uuid.UUID(str(config.get("connection_id"))), t)
        threshold = float(config["threshold"])
    except (KeyError, ValueError, TypeError):
        raise AppError("Alerts need connection_id, sql, threshold and comparison.", code="invalid_input", status=422)
    comparison = config.get("comparison", "above")
    if comparison not in ("above", "below"):
        raise AppError("comparison must be 'above' or 'below'.", code="invalid_input", status=422)
    try:
        res = execute_saved_sql(conn, db, str(config.get("sql", "")))
    except (SQLPolicyError, ConnectorError) as e:
        raise AppError(f"The alert query is not valid: {e}", code="invalid_query", status=422)
    column = config.get("column") or (res["columns"][-1] if res["columns"] else "")
    if column not in res["columns"]:
        raise AppError("The alert column is not in the query result.", code="invalid_input", status=422)
    return {"connection_id": str(conn.id), "sql": config["sql"], "threshold": threshold, "comparison": comparison, "column": column}


@router.get("")
def list_automations(db: DB, t: TenantContext = require(Perm.VIEW)):
    rows = db.scalars(select(Automation).where(Automation.org_id == t.org_id).order_by(Automation.created_at.desc())).all()
    return [auto_out(a) for a in rows]


@router.post("", status_code=201)
def create(body: AutomationIn, db: DB, t: TenantContext = require(Perm.AUTOMATIONS_MANAGE)):
    config = _validate(db, t, body.kind, body.config, body.recipients, body.schedule)
    a = Automation(org_id=t.org_id, name=body.name, kind=body.kind, schedule=body.schedule, config=config,
                   recipients=[str(r) for r in body.recipients], notify_email=body.notify_email, created_by=t.user_id)
    db.add(a)
    db.flush()
    audit(db, "automation.created", **t.audit_kwargs(), resource_type="automation", resource_id=a.id, details={"kind": a.kind})
    return auto_out(a)


@router.patch("/{aid}")
def update(aid: uuid.UUID, body: AutomationUpdate, db: DB, t: TenantContext = require(Perm.AUTOMATIONS_MANAGE)):
    a = get_owned(db, Automation, aid, t)
    schedule = body.schedule or a.schedule
    recipients = body.recipients if body.recipients is not None else [uuid.UUID(r) for r in a.recipients]
    config = _validate(db, t, a.kind, body.config if body.config is not None else a.config, recipients, schedule)
    changed_scope = body.schedule or body.config is not None or body.recipients is not None or body.notify_email is not None
    a.name = body.name or a.name
    a.schedule, a.config, a.recipients = schedule, config, [str(r) for r in recipients]
    if body.notify_email is not None:
        a.notify_email = body.notify_email
    if changed_scope and a.status in ("active", "pending_approval"):
        if a.status == "pending_approval" and a.approval_id:
            # The approver was shown the old configuration: withdraw that request rather than let it
            # activate something different.
            pending = db.get(Approval, a.approval_id)
            if pending and pending.status == "pending":
                pending.status = "cancelled"
        a.status, a.next_run_at = "draft", None  # material change: re-approval required
    audit(db, "automation.updated", **t.audit_kwargs(), resource_type="automation", resource_id=a.id)
    return auto_out(a)


@router.post("/{aid}/activate")
def activate(aid: uuid.UUID, db: DB, t: TenantContext = require(Perm.AUTOMATIONS_MANAGE)):
    a = get_owned(db, Automation, aid, t)
    if a.status in ("active", "pending_approval"):
        raise AppError(f"The automation is already {a.status.replace('_', ' ')}.", code="invalid_state", status=409)
    check_quota(db, t.org, "automations")
    risks = ["Runs automatically on a schedule and consumes AI budget each time."]
    if a.notify_email:
        risks.append("Sends email notifications to recipients.")
    if a.kind == "report":
        risks.append("Generated reports are shared with the whole workspace.")
    ap = create_approval(db, t.org_id, t.user_id, "activate_automation", f"Activate automation '{a.name}'",
                         reason=f"Schedule: {a.schedule} (UTC). Kind: {a.kind}.",
                         details={"automation_id": str(a.id), "name": a.name, "kind": a.kind, "schedule": a.schedule,
                                  "config": {k: v for k, v in a.config.items() if k != "sql"}, "recipients": a.recipients},
                         destination="Workspace members" + (" (in-app and email)" if a.notify_email else " (in-app)"),
                         risks=risks)
    a.status, a.approval_id = "pending_approval", ap.id
    audit(db, "approval.requested", **t.audit_kwargs(), resource_type="approval", resource_id=ap.id,
          details={"action": "activate_automation"})
    return auto_out(a)


@router.post("/{aid}/pause")
def pause(aid: uuid.UUID, db: DB, t: TenantContext = require(Perm.AUTOMATIONS_MANAGE)):
    a = get_owned(db, Automation, aid, t)
    a.status, a.next_run_at = "paused", None
    audit(db, "automation.paused", **t.audit_kwargs(), resource_type="automation", resource_id=a.id)
    return auto_out(a)


@router.post("/{aid}/run")
def run_now(aid: uuid.UUID, db: DB, t: TenantContext = require(Perm.AUTOMATIONS_MANAGE)):
    a = get_owned(db, Automation, aid, t)
    if a.status != "active":
        raise AppError("Only active (approved) automations can run.", code="invalid_state", status=409)
    occurrence = utcnow().replace(second=0, microsecond=0).isoformat()
    job = jobs.enqueue(db, t.org_id, "run_automation", {"automation_id": str(a.id), "occurrence": f"manual-{occurrence}"},
                       title=f"Automation: {a.name}", created_by=t.user_id, idempotency_key=f"auto:{a.id}:manual-{occurrence}")
    return {"job_id": str(job.id)}


@router.get("/{aid}/history")
def history(aid: uuid.UUID, db: DB, t: TenantContext = require(Perm.VIEW)):
    a = get_owned(db, Automation, aid, t)
    rows = db.scalars(select(Job).where(Job.org_id == t.org_id, Job.kind == "run_automation",
                                        Job.payload["automation_id"].astext == str(a.id)).order_by(Job.created_at.desc()).limit(50)).all()
    return [{"id": str(j.id), "status": j.status, "occurrence": j.payload.get("occurrence"), "result": j.result,
             "error": j.error, "created_at": j.created_at.isoformat()} for j in rows]


@router.delete("/{aid}")
def delete(aid: uuid.UUID, db: DB, t: TenantContext = require(Perm.AUTOMATIONS_MANAGE)):
    a = get_owned(db, Automation, aid, t)
    audit(db, "automation.deleted", **t.audit_kwargs(), resource_type="automation", resource_id=a.id)
    db.delete(a)
    return {"ok": True}


_ = next_run
