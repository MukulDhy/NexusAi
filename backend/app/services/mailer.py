"""Email via the outbox table. Rows are written in the caller's transaction and delivered
by the worker exactly once (status transitions pending -> sent/failed)."""

import logging
import smtplib
import uuid
from email.message import EmailMessage

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import EmailOutbox, utcnow

log = logging.getLogger("nexus.mailer")


def queue_email(db: Session, to: str, subject: str, body: str, org_id: uuid.UUID | None = None) -> EmailOutbox:
    subject = " ".join(subject.split())[:300]  # no line breaks: they would break (or inject into) mail headers
    m = EmailOutbox(to_email=to, subject=subject, body=body, org_id=org_id)
    db.add(m)
    db.flush()
    return m


def deliver_pending(db: Session, limit: int = 20) -> int:
    s = get_settings()
    rows = db.scalars(
        select(EmailOutbox).where(EmailOutbox.status == "pending", EmailOutbox.attempts < 5)
        .order_by(EmailOutbox.created_at).limit(limit).with_for_update(skip_locked=True)
    ).all()
    for m in rows:
        m.attempts += 1
        try:
            if s.mailer == "smtp":
                msg = EmailMessage()
                msg["From"], msg["To"], msg["Subject"] = s.smtp_from, m.to_email, m.subject
                msg.set_content(m.body)
                with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=15) as smtp:
                    smtp.starttls()
                    if s.smtp_user:
                        smtp.login(s.smtp_user, s.smtp_password)
                    smtp.send_message(msg)
            else:
                # Development: the message stays readable in the dev mailbox (/v1/dev/mailbox).
                log.info("console mail to=%s subject=%s", m.to_email, m.subject)
            m.status, m.sent_at, m.error = "sent", utcnow(), None
        except Exception as e:  # noqa: BLE001
            m.error = type(e).__name__
            if m.attempts >= 5:
                m.status = "failed"
    return len(rows)
