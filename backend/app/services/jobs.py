"""Durable background jobs on PostgreSQL (SELECT ... FOR UPDATE SKIP LOCKED).

- Idempotency keys make enqueueing safe to retry (same key -> same job).
- Workers claim jobs atomically; stale locks (crashed worker) are recovered.
- Transient failures retry with exponential backoff up to max_attempts.
- Cancellation is cooperative: handlers call ctx.check_cancel() between steps.
- Handlers must record completed external side effects (e.g. via idempotency keys) so a
  retried job never repeats them.
"""

from __future__ import annotations

import logging
import os
import socket
import threading
import time
import traceback
import uuid
from collections.abc import Callable
from datetime import timedelta

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.db import session_scope
from app.models import Job, utcnow

log = logging.getLogger("nexus.jobs")

WORKER_ID = f"{socket.gethostname()}-{os.getpid()}"
SAFE_ERRORS = {"ConnectorError", "GatewayError", "NoModelConfigured", "SQLPolicyError", "ParseError", "QuotaExceeded"}
HANDLERS: dict[str, Callable[["JobContext"], dict | None]] = {}


class JobCancelled(Exception):
    pass


class RetryableJobError(Exception):
    pass


def handler(kind: str):
    def deco(fn):
        HANDLERS[kind] = fn
        return fn

    return deco


def enqueue(
    db: Session,
    org_id: uuid.UUID,
    kind: str,
    payload: dict,
    *,
    title: str = "",
    created_by: uuid.UUID | None = None,
    idempotency_key: str | None = None,
    max_attempts: int = 3,
    run_after=None,
) -> Job:
    values = dict(
        id=uuid.uuid4(), org_id=org_id, kind=kind, title=title or kind, payload=payload, created_by=created_by,
        idempotency_key=idempotency_key, max_attempts=max_attempts, status="queued",
        run_after=run_after or utcnow(), created_at=utcnow(), progress=0, attempts=0, result={},
        cancel_requested=False, progress_message="",
    )
    stmt = insert(Job).values(**values)
    if idempotency_key:
        stmt = stmt.on_conflict_do_nothing(index_elements=["idempotency_key"])
    db.execute(stmt)
    db.flush()
    if idempotency_key:
        return db.scalar(select(Job).where(Job.idempotency_key == idempotency_key))
    return db.get(Job, values["id"])


class JobContext:
    def __init__(self, job_id: uuid.UUID, org_id: uuid.UUID, payload: dict, attempt: int):
        self.job_id, self.org_id, self.payload, self.attempt = job_id, org_id, payload, attempt
        self._last_check = 0.0

    def progress(self, pct: int, message: str = "") -> None:
        with session_scope() as db:
            db.execute(update(Job).where(Job.id == self.job_id).values(
                progress=max(0, min(100, pct)), progress_message=message[:300], locked_at=utcnow()))

    def check_cancel(self) -> None:
        with session_scope() as db:
            if db.scalar(select(Job.cancel_requested).where(Job.id == self.job_id)):
                raise JobCancelled()


def claim_next(db: Session) -> Job | None:
    job = db.scalar(
        select(Job).where(Job.status == "queued", Job.run_after <= utcnow())
        .order_by(Job.run_after).limit(1).with_for_update(skip_locked=True)
    )
    if job:
        job.status, job.locked_by, job.locked_at = "running", WORKER_ID, utcnow()
        job.started_at = job.started_at or utcnow()
        job.attempts += 1
    return job


def recover_stale(db: Session, stale_after: timedelta = timedelta(minutes=15)) -> int:
    rows = db.scalars(
        select(Job).where(Job.status == "running", Job.locked_at < utcnow() - stale_after).with_for_update(skip_locked=True)
    ).all()
    for j in rows:
        if j.attempts >= j.max_attempts:
            j.status, j.error, j.finished_at = "failed", "The job was interrupted too many times.", utcnow()
        else:
            j.status, j.locked_by = "queued", None
    return len(rows)


def run_one() -> bool:
    with session_scope() as db:
        job = claim_next(db)
        if not job:
            return False
        jid, org_id, kind, payload, attempt, max_attempts = job.id, job.org_id, job.kind, dict(job.payload), job.attempts, job.max_attempts
        if job.cancel_requested:
            job.status, job.finished_at = "cancelled", utcnow()
            return True
    fn = HANDLERS.get(kind)
    ctx = JobContext(jid, org_id, payload, attempt)
    try:
        if fn is None:
            raise RuntimeError(f"No handler for job kind {kind}")
        result = fn(ctx) or {}
        with session_scope() as db:
            db.execute(update(Job).where(Job.id == jid).values(
                status="succeeded", result=result, progress=100, finished_at=utcnow(), error=None))
    except JobCancelled:
        with session_scope() as db:
            db.execute(update(Job).where(Job.id == jid).values(status="cancelled", finished_at=utcnow()))
    except RetryableJobError as e:
        with session_scope() as db:
            if attempt < max_attempts:
                delay = timedelta(seconds=min(300, 5 * 2 ** attempt))
                db.execute(update(Job).where(Job.id == jid).values(
                    status="queued", run_after=utcnow() + delay, error=str(e)[:500], locked_by=None))
            else:
                db.execute(update(Job).where(Job.id == jid).values(status="failed", error=str(e)[:500], finished_at=utcnow()))
    except Exception as e:  # noqa: BLE001
        log.error("job %s (%s) failed: %s", jid, kind, traceback.format_exc())
        safe = type(e).__name__ in SAFE_ERRORS or isinstance(e, ValueError)
        msg = str(e) if safe else "The job failed unexpectedly. Retry it, or contact an administrator."
        with session_scope() as db:
            db.execute(update(Job).where(Job.id == jid).values(status="failed", error=msg[:500], finished_at=utcnow()))
    return True


class Worker:
    """Polling worker. Also drives periodic tasks (email delivery, automation scheduling)."""

    def __init__(self, poll_s: float = 1.0):
        self.poll_s = poll_s
        self._stop = threading.Event()
        self._last_periodic = 0.0

    def stop(self) -> None:
        self._stop.set()

    def periodic(self) -> None:
        from app.services.automations import schedule_due
        from app.services.mailer import deliver_pending

        with session_scope() as db:
            recover_stale(db)
            deliver_pending(db)
        with session_scope() as db:
            schedule_due(db)

    def run_forever(self) -> None:
        import app.services.handlers  # noqa: F401  (register handlers)

        log.info("worker %s started", WORKER_ID)
        while not self._stop.is_set():
            try:
                if time.monotonic() - self._last_periodic > 10:
                    self._last_periodic = time.monotonic()
                    self.periodic()
                worked = run_one()
            except Exception:  # noqa: BLE001
                log.exception("worker loop error")
                worked = False
            if not worked:
                self._stop.wait(self.poll_s)


def start_background_worker() -> Worker:
    w = Worker()
    threading.Thread(target=w.run_forever, name="nexus-worker", daemon=True).start()
    return w
