"""NexusAI API application."""

import logging
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text

from app.api.errors import install_error_handlers
from app.api.routers import (
    admin, ai_keys, approvals, audit_logs, auth, automations, billing, chat, connections, dashboards, diagnostics, documents,
    features, jobs, notifications, orgs, reports,
)
from app.config import get_settings
from app.db import get_engine
from app.observability import configure_logging, metrics, set_request_id

log = logging.getLogger("nexus")


@asynccontextmanager
async def lifespan(_: FastAPI):
    settings = get_settings()
    if settings.env != "test":
        configure_logging(buffer_size=settings.log_buffer_size)
    if settings.env == "development":
        from app.localdb import prepare_database

        prepare_database()
    worker = None
    if settings.run_worker_in_process and settings.env != "test":
        from app.services.jobs import start_background_worker

        worker = start_background_worker()
    yield
    if worker:
        worker.stop()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title="NexusAI", version="0.3.0", lifespan=lifespan,
                  docs_url="/docs" if not settings.is_production else None)
    install_error_handlers(app)

    app.add_middleware(
        CORSMiddleware, allow_origins=settings.cors_origins, allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"], allow_headers=["Content-Type", "X-Requested-With", "Authorization"],
    )

    @app.middleware("http")
    async def request_context(request: Request, call_next):
        rid = set_request_id(request.headers.get("x-request-id", "")[:64] or None)
        start = time.perf_counter()
        response = await call_next(request)
        ms = (time.perf_counter() - start) * 1000
        route = request.scope.get("route")
        metrics.record_request(getattr(route, "path", request.url.path), response.status_code, ms)
        response.headers["X-Request-ID"] = rid
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        if settings.is_production:
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        return response

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.get("/ready")
    def ready():
        with get_engine().connect() as c:
            c.execute(text("SELECT 1"))
        return {"status": "ready"}

    for r in (auth, orgs, connections, documents, chat, dashboards, reports, jobs, approvals, automations,
              billing, audit_logs, admin, diagnostics, notifications, ai_keys, features):
        app.include_router(r.router)
    app.include_router(diagnostics.root_router)
    return app


app = create_app()
