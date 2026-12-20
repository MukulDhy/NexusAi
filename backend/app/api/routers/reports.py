"""Reports: generate (background), view, edit, regenerate, share, export, send (approval)."""

import hashlib
import uuid
from typing import Literal

from fastapi import APIRouter
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, EmailStr, Field
from sqlalchemy import or_, select

from app.api.deps import DB, Tenant, get_owned, require, TenantContext
from app.features import feature_gate
from app.api.errors import AppError, Forbidden, NotFound
from app.models import Job, Report, utcnow
from app.security.rbac import Perm
from app.services import jobs
from app.services.approvals import create_approval
from app.services.audit import audit
from app.services.plans import check_quota
from app.services.reports import to_docx, to_html

router = APIRouter(prefix="/v1/reports", tags=["reports"], dependencies=[feature_gate("reports")])

KINDS = ["daily", "weekly", "monthly_financial", "customer", "product", "market_research", "inventory", "executive", "custom"]
TEMPLATES = {
    "daily": "Daily business report for the most recent full day in the data: revenue, orders, AOV, top products, notable changes vs the previous day.",
    "weekly": "Weekly performance report for the last full week: revenue, orders, AOV and returns vs the previous week, top categories and products, inventory risks.",
    "monthly_financial": "Monthly financial summary for the last full month: revenue, net revenue after refunds, gross profit and margin by category, comparison with the previous month and the same month last year.",
    "customer": "Customer analysis: new vs returning customers by month, segments and regions by revenue, customers who stopped purchasing (churn risk), top customers.",
    "product": "Product performance report: top and bottom products by revenue and profit, return rates by product, category trends over the last two quarters.",
    "market_research": "Market research report: current e-commerce trends relevant to our categories, compared with our own sales trends.",
    "inventory": "Inventory report: products at or below reorder point, days of cover by product, products likely to run out of stock, supplier lead times.",
    "executive": "Executive summary of business performance this year vs last year: revenue, profit, orders, customers, key risks and opportunities, referencing internal documents where relevant.",
}


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ReportIn(Strict):
    title: str = Field(default="", max_length=200)
    kind: Literal["daily", "weekly", "monthly_financial", "customer", "product", "market_research", "inventory", "executive", "custom"] = "custom"
    prompt: str = Field(default="", max_length=4000)


class ReportUpdate(Strict):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    content_md: str | None = Field(default=None, max_length=400000)
    visibility: Literal["private", "org"] | None = None


class SendIn(Strict):
    recipients: list[EmailStr] = Field(min_length=1, max_length=20)
    message: str = Field(default="", max_length=2000)


def _can_view(r: Report, t: Tenant) -> bool:
    return r.created_by == t.user_id or r.visibility == "org" or t.role in ("owner", "admin")


def _get(db, t, rid, edit=False) -> Report:
    r = get_owned(db, Report, rid, t)
    if not _can_view(r, t):
        raise NotFound("Not found.")
    if edit and not (t.can(Perm.REPORTS_CREATE) and (r.created_by == t.user_id or t.role in ("owner", "admin"))):
        raise Forbidden("You cannot edit this report.")
    return r


def report_out(r: Report, t: Tenant, full=False, job: Job | None = None) -> dict:
    out = {"id": str(r.id), "title": r.title, "kind": r.kind, "status": r.status, "visibility": r.visibility,
           "created_by": str(r.created_by), "created_at": r.created_at.isoformat(), "updated_at": r.updated_at.isoformat(),
           "job_id": str(r.job_id) if r.job_id else None,
           "can_edit": t.can(Perm.REPORTS_CREATE) and (r.created_by == t.user_id or t.role in ("owner", "admin"))}
    if job:
        out.update(progress=job.progress, progress_message=job.progress_message, job_status=job.status, job_error=job.error)
    if full:
        out.update(prompt=r.prompt, content_md=r.content_md, artifacts=r.artifacts)
    return out


@router.get("/templates")
def templates(t: TenantContext = require(Perm.VIEW)):
    return [{"kind": k, "prompt": v} for k, v in TEMPLATES.items()]


@router.get("")
def list_reports(db: DB, t: TenantContext = require(Perm.VIEW)):
    q = select(Report).where(Report.org_id == t.org_id)
    if t.role not in ("owner", "admin"):
        q = q.where(or_(Report.created_by == t.user_id, Report.visibility == "org"))
    rows = db.scalars(q.order_by(Report.updated_at.desc()).limit(300)).all()
    jmap = {j.id: j for j in db.scalars(select(Job).where(Job.id.in_([r.job_id for r in rows if r.job_id])))}
    return [report_out(r, t, job=jmap.get(r.job_id)) for r in rows]


def _enqueue(db, t: Tenant, r: Report, attempt: int = 1) -> None:
    job = jobs.enqueue(db, t.org_id, "generate_report", {"report_id": str(r.id)}, title=f"Report: {r.title}",
                       created_by=t.user_id, idempotency_key=f"report:{r.id}:{attempt}:{utcnow().timestamp():.0f}", max_attempts=1)
    r.job_id, r.status = job.id, "generating"


@router.post("", status_code=201)
def create_report(body: ReportIn, db: DB, t: TenantContext = require(Perm.REPORTS_CREATE)):
    check_quota(db, t.org, "reports")
    prompt = body.prompt or TEMPLATES.get(body.kind, "")
    if not prompt:
        raise AppError("Describe what the report should cover.", code="invalid_input", status=422)
    r = Report(org_id=t.org_id, title=body.title or body.kind.replace("_", " ").title() + " report", kind=body.kind,
               prompt=prompt, created_by=t.user_id)
    db.add(r)
    db.flush()
    _enqueue(db, t, r)
    audit(db, "report.requested", **t.audit_kwargs(), resource_type="report", resource_id=r.id, details={"kind": body.kind})
    return report_out(r, t, True)


@router.get("/{rid}")
def get_report(rid: uuid.UUID, db: DB, t: TenantContext = require(Perm.VIEW)):
    r = _get(db, t, rid)
    return report_out(r, t, True, db.get(Job, r.job_id) if r.job_id else None)


@router.patch("/{rid}")
def update_report(rid: uuid.UUID, body: ReportUpdate, db: DB, t: TenantContext = require(Perm.VIEW)):
    r = _get(db, t, rid, edit=True)
    if body.title is not None:
        r.title = body.title
    if body.content_md is not None:
        r.content_md = body.content_md
    if body.visibility is not None and body.visibility != r.visibility:
        r.visibility = body.visibility
        audit(db, "report.shared" if body.visibility == "org" else "report.unshared", **t.audit_kwargs(),
              resource_type="report", resource_id=r.id)
    r.updated_at = utcnow()
    return report_out(r, t, True)


@router.post("/{rid}/regenerate")
def regenerate(rid: uuid.UUID, db: DB, t: TenantContext = require(Perm.REPORTS_CREATE)):
    r = _get(db, t, rid, edit=True)
    if r.status == "generating":
        raise AppError("The report is already being generated.", code="invalid_state", status=409)
    check_quota(db, t.org, "reports")
    _enqueue(db, t, r, 2)
    return report_out(r, t, True)


@router.delete("/{rid}")
def delete_report(rid: uuid.UUID, db: DB, t: TenantContext = require(Perm.VIEW)):
    r = _get(db, t, rid, edit=True)
    if r.job_id:
        j = db.get(Job, r.job_id)
        if j and j.status in ("queued", "running"):
            j.cancel_requested = True
    audit(db, "report.deleted", **t.audit_kwargs(), resource_type="report", resource_id=r.id)
    db.delete(r)
    return {"ok": True}


@router.get("/{rid}/export", dependencies=[feature_gate("exports")])
def export(rid: uuid.UUID, db: DB, t: TenantContext = require(Perm.VIEW), format: Literal["md", "html", "docx"] = "md"):
    r = _get(db, t, rid)
    audit(db, "report.exported", **t.audit_kwargs(), resource_type="report", resource_id=r.id, details={"format": format})
    name = "".join(ch if (ch.isascii() and ch.isalnum()) else "-" for ch in r.title)[:60] or "report"
    if format == "html":
        return Response(to_html(r), media_type="text/html", headers={"Content-Disposition": f'attachment; filename="{name}.html"'})
    if format == "docx":
        return Response(to_docx(r), media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                        headers={"Content-Disposition": f'attachment; filename="{name}.docx"'})
    return Response(r.content_md, media_type="text/markdown", headers={"Content-Disposition": f'attachment; filename="{name}.md"'})


@router.post("/{rid}/send", status_code=202)
def send(rid: uuid.UUID, body: SendIn, db: DB, t: TenantContext = require(Perm.REPORTS_CREATE)):
    """Emailing a report is an external disclosure: it requires an approval first."""
    r = _get(db, t, rid)
    if r.status != "draft" or not r.content_md:
        raise AppError("Only completed reports can be sent.", code="invalid_state", status=409)
    recipients = sorted({e.lower() for e in body.recipients})
    a = create_approval(
        db, t.org_id, t.user_id, "send_report", f"Email report '{r.title}'",
        reason=f"{t.user.full_name or t.user.email} wants to email this report.",
        details={"report_id": str(r.id), "report_title": r.title, "recipients": recipients, "message": body.message,
                 "content_chars": len(r.content_md),
                 "content_sha256": hashlib.sha256(r.content_md.encode()).hexdigest()},
        destination=", ".join(recipients),
        risks=["The full report text, including business figures, leaves NexusAI by email.",
               "Recipients outside the organisation can forward it."],
    )
    audit(db, "approval.requested", **t.audit_kwargs(), resource_type="approval", resource_id=a.id, details={"action": "send_report"})
    return {"approval_id": str(a.id), "status": "pending"}
