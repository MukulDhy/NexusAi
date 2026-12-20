"""System readiness checks for the System health page.

Each check returns {id, label, status: pass|warn|fail, message, hint}. Messages never contain secrets,
connection strings or filesystem paths (storage detail is shown to platform admins only).
"""

import json
import logging
import shutil
import tempfile
import time
import uuid
from datetime import timedelta

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.config import BACKEND_DIR, get_settings
from app.features import REGISTRY, features_file
from app.models import EmailOutbox, Job, PlatformSetting, utcnow
from app.services.jobs import HEARTBEAT_PREFIX

log = logging.getLogger("nexus.health")
WORKER_FRESH = timedelta(seconds=60)


def _c(id_: str, label: str, status: str, message: str, hint: str = "", **extra) -> dict:
    return {"id": id_, "label": label, "status": status, "message": message, "hint": hint, **extra}


def check_database(db: Session) -> dict:
    t0 = time.perf_counter()
    try:
        db.execute(text("SELECT 1"))
    except Exception:  # noqa: BLE001
        return _c("database", "Database", "fail", "The metadata database is not reachable.",
                  "Check NEXUS_DATABASE_URL and that PostgreSQL is running.")
    ms = int((time.perf_counter() - t0) * 1000)
    if ms > 250:
        return _c("database", "Database", "warn", f"Reachable but slow ({ms} ms for a trivial query).",
                  "Check database load, network latency and connection pool settings.", latency_ms=ms)
    return _c("database", "Database", "pass", f"Reachable ({ms} ms).", latency_ms=ms)


def check_migrations(db: Session) -> dict:
    try:
        from alembic.config import Config
        from alembic.script import ScriptDirectory

        cfg = Config()
        cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
        heads = set(ScriptDirectory.from_config(cfg).get_heads())
    except Exception:  # noqa: BLE001
        return _c("migrations", "Database migrations", "warn", "Could not read the migration scripts to compare versions.",
                  "Run `alembic upgrade head` from the backend directory.")
    try:
        current = {r[0] for r in db.execute(text("SELECT version_num FROM alembic_version"))}
    except Exception:  # noqa: BLE001
        return _c("migrations", "Database migrations", "fail", "The database has no migration version.",
                  "Run `alembic upgrade head` from the backend directory.")
    if current == heads:
        return _c("migrations", "Database migrations", "pass", f"At head ({', '.join(sorted(current))}).")
    return _c("migrations", "Database migrations", "fail",
              f"Database is at {', '.join(sorted(current)) or 'nothing'}, code expects {', '.join(sorted(heads))}.",
              "Run `alembic upgrade head` from the backend directory, then restart the API and worker.")


def check_worker(db: Session, org_id: uuid.UUID | None) -> dict:
    now = utcnow()
    rows = db.scalars(select(PlatformSetting).where(PlatformSetting.key.like(HEARTBEAT_PREFIX + "%"))).all()
    fresh = [r for r in rows if now - r.updated_at <= WORKER_FRESH]
    q = select(func.min(Job.run_after)).where(Job.status == "queued", Job.run_after <= now)
    if org_id:
        q = q.where(Job.org_id == org_id)
    oldest = db.scalar(q)
    waiting = int((now - oldest).total_seconds()) if oldest else 0
    last_jobs = [r.value.get("last_job_at") for r in rows if (r.value or {}).get("last_job_at")]
    last = max(last_jobs) if last_jobs else None
    extra = {"workers": len(fresh), "last_job_at": last, "oldest_queued_s": waiting}
    if fresh:
        if waiting > 300:
            return _c("worker", "Background worker", "warn", f"{len(fresh)} worker(s) alive, but the oldest queued job has waited {waiting}s.",
                      "The queue may be saturated or a job handler is stuck. Check the Jobs tab and server logs.", **extra)
        return _c("worker", "Background worker", "pass", f"{len(fresh)} worker(s) alive" + (f"; last job finished {last}." if last else "; no job processed yet."), **extra)
    if waiting > 120:
        return _c("worker", "Background worker", "fail", f"No worker heartbeat and the oldest queued job has waited {waiting}s.",
                  "Start a worker (`python -m app.worker`) or set NEXUS_RUN_WORKER_IN_PROCESS=true.", **extra)
    return _c("worker", "Background worker", "warn", "No worker heartbeat in the last minute.",
              "Jobs (document indexing, reports, schema sync) only run while a worker is up: `python -m app.worker`, "
              "or NEXUS_RUN_WORKER_IN_PROCESS=true.", **extra)


def check_storage(detail: bool) -> dict:
    d = get_settings().storage_dir
    try:
        d.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=d, prefix=".health-", delete=True) as f:
            f.write(b"ok")
        usage = shutil.disk_usage(d)
    except OSError:
        return _c("storage", "File storage", "fail", "The storage directory is not writable." + (f" ({d})" if detail else ""),
                  "Create the directory and give the API/worker user write access (NEXUS_STORAGE_DIR).")
    free_gb = usage.free / 1e9
    pct = usage.free / usage.total * 100 if usage.total else 100
    if free_gb < 1 or pct < 5:
        return _c("storage", "File storage", "warn", f"Writable, but only {free_gb:.1f} GB ({pct:.0f}%) free.",
                  "Free disk space or move NEXUS_STORAGE_DIR to a larger volume; uploads fail when the disk is full.")
    return _c("storage", "File storage", "pass", f"Writable, {free_gb:.1f} GB free.")


def check_ai_provider() -> dict:
    from app.ai.gateway import get_gateway

    gw = get_gateway()
    names = sorted(gw.providers)
    if gw.enabled:
        return _c("ai_provider", "AI provider", "pass", f"Configured: {', '.join(names)}.")
    return _c("ai_provider", "AI provider", "warn", "No platform AI provider is configured; only users with personal keys can ask questions.",
              "Set NEXUS_ANTHROPIC_API_KEY, NEXUS_OPENAI_API_KEY or NEXUS_COMPAT_BASE_URL (and NEXUS_MODEL_FAST/SMART), or have users add keys in Settings.")


def check_search() -> dict:
    s = get_settings()
    p = s.search_provider
    if not p:
        return _c("search", "Web search provider", "warn", "Not configured; web research is unavailable.",
                  "Optional. Set NEXUS_SEARCH_PROVIDER to tavily, brave or searxng with its key/URL.")
    ok = {"tavily": bool(s.tavily_api_key), "brave": bool(s.brave_api_key), "searxng": bool(s.searxng_url)}[p]
    if ok:
        return _c("search", "Web search provider", "pass", f"Configured: {p}.")
    need = {"tavily": "NEXUS_TAVILY_API_KEY", "brave": "NEXUS_BRAVE_API_KEY", "searxng": "NEXUS_SEARXNG_URL"}[p]
    return _c("search", "Web search provider", "fail", f"Provider is set to {p} but its credentials are missing.", f"Set {need}.")


def check_mailer(db: Session, org_id: uuid.UUID | None) -> dict:
    s = get_settings()
    now = utcnow()
    base = [EmailOutbox.org_id == org_id] if org_id else []
    failed = db.scalar(select(func.count()).select_from(EmailOutbox).where(*base, EmailOutbox.created_at >= now - timedelta(days=1),
                                                                         (EmailOutbox.status == "failed") | (EmailOutbox.attempts >= 5)))
    stuck = db.scalar(select(func.count()).select_from(EmailOutbox).where(*base, EmailOutbox.status == "pending",
                                                                        EmailOutbox.created_at < now - timedelta(minutes=10)))
    extra = {"failed_24h": failed, "stuck_pending": stuck}
    if s.mailer == "smtp":
        if not s.smtp_host:
            return _c("mailer", "Email delivery", "fail", "SMTP is selected but NEXUS_SMTP_HOST is empty.", "Set NEXUS_SMTP_HOST (and user/password).", **extra)
        if failed:
            return _c("mailer", "Email delivery", "warn", f"{failed} email(s) failed in the last 24 hours.",
                      "Check SMTP credentials and the server logs for 'mailer' errors.", **extra)
        if stuck:
            return _c("mailer", "Email delivery", "warn", f"{stuck} email(s) pending for over 10 minutes.", "Is the worker running?", **extra)
        return _c("mailer", "Email delivery", "pass", "SMTP configured.", **extra)
    if s.is_production:
        return _c("mailer", "Email delivery", "warn", "Mailer is 'console': emails are stored but never sent.",
                  "Set NEXUS_MAILER=smtp and the SMTP settings so invitations and password resets reach people.", **extra)
    return _c("mailer", "Email delivery", "pass", "Console mailer (development): emails are stored in the outbox, not sent.", **extra)


def check_features_file() -> dict:
    p = features_file()
    if not p.exists():
        return _c("features_file", "Feature config file", "warn", "No features file found; registry defaults apply.",
                  "Ship config/features.json with the API (or set NEXUS_FEATURES_FILE).")
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _c("features_file", "Feature config file", "fail", "The features file is not valid JSON; registry defaults are in use.",
                  "Fix the JSON syntax in config/features.json.")
    if not isinstance(raw, dict):
        return _c("features_file", "Feature config file", "fail", "The features file must be a JSON object of feature: true/false.", "Fix config/features.json.")
    unknown = sorted(k for k in raw if k not in REGISTRY)
    bad = sorted(k for k, v in raw.items() if k in REGISTRY and not isinstance(v, bool))
    if unknown or bad:
        return _c("features_file", "Feature config file", "warn",
                  "Ignored entries: " + ", ".join([f"{k} (unknown)" for k in unknown] + [f"{k} (not true/false)" for k in bad]),
                  "Remove or correct those keys in config/features.json.")
    return _c("features_file", "Feature config file", "pass", f"Valid ({len(raw)} switches).")


def check_config() -> dict:
    s = get_settings()
    issues = []
    if s.secret_key.startswith("dev-only"):
        issues.append("NEXUS_SECRET_KEY is the development default")
    if s.is_production and not s.cookie_secure:
        issues.append("NEXUS_COOKIE_SECURE is off in production")
    if s.metrics_enabled and not s.metrics_token:
        issues.append("/metrics is enabled without a token (platform-admin sign-in required)")
    if issues:
        return _c("config", "Security configuration", "warn" if not s.is_production else "fail", "; ".join(issues) + ".",
                  "Set a unique NEXUS_SECRET_KEY (32+ chars) and secure cookies for any shared deployment.")
    return _c("config", "Security configuration", "pass", "No insecure defaults detected.")


def run_checks(db: Session, org_id: uuid.UUID | None, platform: bool) -> dict:
    """org_id scopes queue/mail figures to one workspace; platform=True adds filesystem detail."""
    checks = [check_database(db), check_migrations(db), check_worker(db, org_id), check_storage(platform), check_ai_provider(),
              check_search(), check_mailer(db, org_id), check_features_file()]
    if platform:
        checks.append(check_config())
    order = {"fail": 0, "warn": 1, "pass": 2}
    overall = min((c["status"] for c in checks), key=lambda s: order[s])
    return {"status": overall, "checked_at": utcnow().isoformat(), "checks": checks}
