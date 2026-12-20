"""In-app notifications and the development mailbox."""

import uuid

from fastapi import APIRouter
from sqlalchemy import select, update

from app.api.deps import DB, Auth, Tenant
from app.api.errors import NotFound
from app.config import get_settings
from app.models import EmailOutbox, Notification, utcnow

router = APIRouter(prefix="/v1", tags=["notifications"])


@router.get("/notifications")
def list_notifications(db: DB, t: Tenant):
    rows = db.scalars(select(Notification).where(Notification.org_id == t.org_id, Notification.user_id == t.user_id)
                      .order_by(Notification.created_at.desc()).limit(50)).all()
    return [{"id": str(n.id), "title": n.title, "body": n.body, "link": n.link, "read": n.read_at is not None,
             "created_at": n.created_at.isoformat()} for n in rows]


@router.post("/notifications/{nid}/read")
def mark_read(nid: uuid.UUID, db: DB, t: Tenant):
    db.execute(update(Notification).where(Notification.id == nid, Notification.user_id == t.user_id).values(read_at=utcnow()))
    return {"ok": True}


@router.post("/notifications/read-all")
def mark_all(db: DB, t: Tenant):
    db.execute(update(Notification).where(Notification.org_id == t.org_id, Notification.user_id == t.user_id,
                                          Notification.read_at.is_(None)).values(read_at=utcnow()))
    return {"ok": True}


@router.get("/dev/mailbox")
def dev_mailbox(db: DB, auth: Auth):
    """Development only: the signed-in user's outgoing emails (verification links, invites)."""
    if get_settings().env == "production" or get_settings().mailer != "console":
        raise NotFound("Not found.")
    rows = db.scalars(select(EmailOutbox).where(EmailOutbox.to_email == auth.user.email)
                      .order_by(EmailOutbox.created_at.desc()).limit(20)).all()
    return [{"subject": m.subject, "body": m.body, "status": m.status, "created_at": m.created_at.isoformat()} for m in rows]
