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

from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.api.errors import is_db_unreachable
from app.db import session_scope
from app.models import Job, PlatformSetting, utcnow
from app.observability import current_request_id, set_request_id

log = logging.getLogger("nexus.jobs")

WORKER_ID = f"{socket.gethostname()}-{os.getpid()}"
SAFE_ERRORS = {"ConnectorError", "GatewayError", "NoModelConfigured", "SQLPolicyError", "ParseError", "QuotaExceeded"}
LAST_JOB_AT = None  # when this process last finished a job attempt (exposed through the worker heartbeat)
HEARTBEAT_PREFIX = "worker:"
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
        cancel_requested=False, progress_message="", request_id=current_request_id(), history=[],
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
        job.history = [*(job.history or [])[-19:], {"attempt": job.attempts, "worker": WORKER_ID,
                                                  "started_at": utcnow().isoformat(), "outcome": "running"}]
    return job


def _close_attempt(job: Job, outcome: str, error: str | None = None) -> None:
    """Mark the current attempt finished in the job's history (error text is the already-safe job error)."""
    hist = list(job.history or [])
    if hist and hist[-1].get("outcome") == "running":
        hist[-1] = {**hist[-1], "finished_at": utcnow().isoformat(), "outcome": outcome, "error": (error or "")[:300]}
    else:
        hist.append({"attempt": job.attempts, "finished_at": utcnow().isoformat(), "outcome": outcome, "error": (error or "")[:300]})
    job.history = hist[-20:]


def _settle(jid: uuid.UUID, outcome: str, **values) -> None:
    """Record the end of an attempt and apply the resulting job state in one transaction."""
    global LAST_JOB_AT
    with session_scope() as db:
        j = db.get(Job, jid)
        if j is None:
            return
        for k, v in values.items():
            setattr(j, k, v)
        _close_attempt(j, outcome, values.get("error"))
    LAST_JOB_AT = utcnow()


def recover_stale(db: Session, stale_after: timedelta = timedelta(minutes=15)) -> int:
    rows = db.scalars(
        select(Job).where(Job.status == "running", Job.locked_at < utcnow() - stale_after).with_for_update(skip_locked=True)
    ).all()
    for j in rows:
        _close_attempt(j, "interrupted", "The worker stopped responding.")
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
        set_request_id(job.request_id or None)  # logs and audit rows written by the handler carry the originating request id
        if job.cancel_requested:
            job.status, job.finished_at = "cancelled", utcnow()
            _close_attempt(job, "cancelled")
            return True
    fn = HANDLERS.get(kind)
    ctx = JobContext(jid, org_id, payload, attempt)
    try:
        if fn is None:
            raise RuntimeError(f"No handler for job kind {kind}")
        result = fn(ctx) or {}
        _settle(jid, "succeeded", status="succeeded", result=result, progress=100, finished_at=utcnow(), error=None)
    except JobCancelled:
        _settle(jid, "cancelled", status="cancelled", finished_at=utcnow())
    except RetryableJobError as e:
        if attempt < max_attempts:
            delay = timedelta(seconds=min(300, 5 * 2 ** attempt))
            _settle(jid, "retry", status="queued", run_after=utcnow() + delay, error=str(e)[:500], locked_by=None)
        else:
            _settle(jid, "failed", status="failed", error=str(e)[:500], finished_at=utcnow())
    except Exception as e:  # noqa: BLE001
        log.error("job %s (%s) failed: %s", jid, kind, traceback.format_exc())
        safe = type(e).__name__ in SAFE_ERRORS or isinstance(e, ValueError)
        msg = str(e) if safe else "The job failed unexpectedly. Retry it, or contact an administrator."
        _settle(jid, "failed", status="failed", error=msg[:500], finished_at=utcnow())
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
        self.heartbeat()
        with session_scope() as db:
            schedule_due(db)

    def heartbeat(self) -> None:
        """Record that this worker is alive (read by the System health page). Never raises."""
        try:
            with session_scope() as db:
                key = (HEARTBEAT_PREFIX + WORKER_ID)[:64]
                value = {"worker": WORKER_ID, "at": utcnow().isoformat(),
                         "last_job_at": LAST_JOB_AT.isoformat() if LAST_JOB_AT else None}
                row = db.get(PlatformSetting, key)
                if row:
                    row.value, row.updated_at = value, utcnow()
                else:
                    db.add(PlatformSetting(key=key, value=value))
                db.execute(delete(PlatformSetting).where(PlatformSetting.key.like(HEARTBEAT_PREFIX + "%"),
                                                         PlatformSetting.updated_at < utcnow() - timedelta(days=2)))
        except Exception:  # noqa: BLE001
            log.warning("worker heartbeat failed", exc_info=True)

    def run_forever(self) -> None:
        import app.services.handlers  # noqa: F401  (register handlers)

        log.info("worker %s started", WORKER_ID)
        down_wait = 0.0  # grows while the database is unreachable
        while not self._stop.is_set():
            try:
                if time.monotonic() - self._last_periodic > 10:
                    self._last_periodic = time.monotonic()
                    self.periodic()
                worked = run_one()
                down_wait = 0.0
            except Exception as e:  # noqa: BLE001
                worked = False
                if is_db_unreachable(e):
                    if not down_wait:
                        log.warning("database unreachable; the worker will keep retrying")
                    down_wait = min(max(down_wait * 2, 1.0), 30.0)
                    self._stop.wait(down_wait)
                    continue
                log.exception("worker loop error")
            if not worked:
                self._stop.wait(self.poll_s)


def start_background_worker() -> Worker:
    w = Worker()
    threading.Thread(target=w.run_forever, name="nexus-worker", daemon=True).start()
    return w
