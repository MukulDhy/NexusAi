"""Human-in-the-loop approvals. The model can only *propose* sensitive actions; execution
happens here, after an authorized human approves, exactly once (executed_at guard)."""

from __future__ import annotations

import hashlib
import uuid
from datetime import timedelta

from sqlalchemy import update
from sqlalchemy.orm import Session

from app.config import get_settings
from app.features import ensure_enabled
from app.models import Approval, Automation, Report, utcnow
from app.services.audit import audit
from app.services.mailer import queue_email

ACTIONS = {"send_report", "activate_automation"}


def create_approval(db: Session, org_id: uuid.UUID, requested_by: uuid.UUID, action: str, title: str, *,
                    reason: str, details: dict, destination: str, risks: list[str], ttl_hours: int = 72) -> Approval:
    assert action in ACTIONS
    ensure_enabled(db, org_id, "approvals")
    a = Approval(org_id=org_id, action=action, title=title[:200], reason=reason, details=details, destination=destination,
                 risks=risks, requested_by=requested_by, expires_at=utcnow() + timedelta(hours=ttl_hours))
    db.add(a)
    db.flush()
    return a


def expire_stale(db: Session, org_id: uuid.UUID) -> None:
    db.execute(update(Approval).where(Approval.org_id == org_id, Approval.status == "pending",
                                      Approval.expires_at < utcnow()).values(status="expired"))


def execute(db: Session, a: Approval) -> dict:
    """Run the approved action once. Caller has verified status == approved."""
    if a.executed_at:
        return {"already_executed": True}
    result: dict = {}
    if a.action == "send_report":
        rep = db.get(Report, uuid.UUID(a.details["report_id"]))
        if not rep or rep.org_id != a.org_id:
            raise ValueError("The report no longer exists.")
        # The approver reviewed a specific version of the report; refuse to send anything else.
        digest = hashlib.sha256((rep.content_md or "").encode()).hexdigest()
        if a.details.get("content_sha256") != digest:
            raise ValueError("The report was edited or regenerated after this request was made. Ask for a new approval.")
        link = f"{get_settings().public_app_url}/app/reports/{rep.id}"
        for email in a.details.get("recipients", []):
            # Body contains the report text: this is the external disclosure that was approved.
            queue_email(db, email, f"Report: {rep.title}", f"{a.details.get('message', '')}\n\n{rep.content_md}\n\n—\nShared from NexusAI ({link})",
                        org_id=a.org_id)
        result = {"sent_to": a.details.get("recipients", [])}
    elif a.action == "activate_automation":
        from app.services.automations import next_run

        auto = db.get(Automation, uuid.UUID(a.details["automation_id"]))
        if not auto or auto.org_id != a.org_id:
            raise ValueError("The automation no longer exists.")
        if auto.status != "pending_approval" or auto.approval_id != a.id:
            raise ValueError("The automation was changed or paused after this request. Request activation again.")
        auto.status, auto.next_run_at = "active", next_run(auto.schedule)
        result = {"automation_id": str(auto.id), "next_run_at": auto.next_run_at.isoformat()}
    a.executed_at = utcnow()
    audit(db, "approval.executed", org_id=a.org_id, actor_id=a.decided_by, resource_type="approval", resource_id=a.id,
          details={"action": a.action, **result})
    return result
