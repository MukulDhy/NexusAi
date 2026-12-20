"""Safe error contract: {code, message, request_id, retryable, details}.

Raw exceptions, stack traces, provider messages and SQL driver errors never reach the
client; they go to server logs keyed by request_id.
"""

import logging

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.observability import current_request_id

log = logging.getLogger("nexus.errors")


class AppError(Exception):
    status = 400
    code = "bad_request"
    retryable = False

    def __init__(self, message: str, *, code: str | None = None, status: int | None = None, details=None):
        super().__init__(message)
        self.message = message
        if code:
            self.code = code
        if status:
            self.status = status
        self.details = details or []


class Unauthorized(AppError):
    status, code = 401, "unauthenticated"


class Forbidden(AppError):
    status, code = 403, "forbidden"


class NotFound(AppError):
    status, code = 404, "not_found"


class Conflict(AppError):
    status, code = 409, "conflict"


class QuotaExceeded(AppError):
    status, code = 429, "quota_exceeded"


class RateLimited(AppError):
    status, code, retryable = 429, "rate_limited", True


class Unavailable(AppError):
    status, code, retryable = 503, "dependency_unavailable", True


def _body(code: str, message: str, retryable: bool, details=None) -> dict:
    return {
        "code": code,
        "message": message,
        "request_id": current_request_id(),
        "retryable": retryable,
        "details": details or [],
    }


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _app_error(_: Request, exc: AppError):
        return JSONResponse(status_code=exc.status, content=_body(exc.code, exc.message, exc.retryable, exc.details))

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError):
        # Do not echo input values back (they may contain secrets).
        details = [
            {"field": ".".join(str(p) for p in e["loc"] if p not in ("body", "query", "path")), "issue": e["msg"]}
            for e in exc.errors()
        ]
        return JSONResponse(status_code=422, content=_body("invalid_input", "Request is invalid.", False, details))

    @app.exception_handler(HTTPException)
    async def _http(_: Request, exc: HTTPException):
        code = {401: "unauthenticated", 403: "forbidden", 404: "not_found", 405: "method_not_allowed"}.get(
            exc.status_code, "http_error"
        )
        msg = exc.detail if isinstance(exc.detail, str) else "Request failed."
        return JSONResponse(status_code=exc.status_code, content=_body(code, msg, False))

    @app.exception_handler(Exception)
    async def _unhandled(_: Request, exc: Exception):
        log.exception("unhandled error")
        return JSONResponse(
            status_code=500, content=_body("internal_error", "Something went wrong. Reference the request id.", True)
        )
