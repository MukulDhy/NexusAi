"""Request ids, structured logging with secret redaction, and simple in-process metrics."""

import contextvars
import json
import logging
import re
import time
import uuid
from collections import defaultdict, deque
from threading import Lock

_request_id: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="")


def current_request_id() -> str:
    return _request_id.get()


def set_request_id(value: str | None = None) -> str:
    rid = value or uuid.uuid4().hex[:16]
    _request_id.set(rid)
    return rid


_SECRET_PATTERNS = [
    re.compile(r"(?i)(password|passwd|pwd|secret|api[_-]?key|token|authorization)(\"?\s*[:=]\s*\"?)([^\s\",}]+)"),
    re.compile(r"postgres(?:ql)?(?:\+\w+)?://[^:\s]+:[^@\s]+@"),
    re.compile(r"sk-[A-Za-z0-9_\-]{16,}"),
]


def redact(text: str) -> str:
    out = text
    out = _SECRET_PATTERNS[0].sub(lambda m: f"{m.group(1)}{m.group(2)}[REDACTED]", out)
    out = _SECRET_PATTERNS[1].sub("postgresql://[REDACTED]@", out)
    out = _SECRET_PATTERNS[2].sub("[REDACTED_KEY]", out)
    return out


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(record.created)),
            "level": record.levelname,
            "logger": record.name,
            "msg": redact(record.getMessage()),
            "request_id": current_request_id(),
        }
        if record.exc_info:
            payload["exc"] = redact(self.formatException(record.exc_info))
        return json.dumps(payload)


def configure_logging(level: str = "INFO") -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level)
    logging.getLogger("httpx").setLevel("WARNING")


class Metrics:
    """Rolling in-process request metrics (last 2000 requests) for the monitoring page.
    Production would export to Prometheus/OpenTelemetry; this keeps R1 dependency-free."""

    def __init__(self, size: int = 2000):
        self._lock = Lock()
        self._req: deque = deque(maxlen=size)
        self.counters: dict[str, int] = defaultdict(int)
        self.started = time.time()

    def record_request(self, path: str, status: int, ms: float) -> None:
        with self._lock:
            self._req.append((time.time(), path, status, ms))
            self.counters["requests_total"] += 1
            if status >= 500:
                self.counters["errors_5xx"] += 1

    def snapshot(self) -> dict:
        with self._lock:
            items = list(self._req)
        lat = sorted(r[3] for r in items)

        def pct(p: float):
            return round(lat[min(len(lat) - 1, int(len(lat) * p))], 1) if lat else None

        return {
            "uptime_s": int(time.time() - self.started),
            "window_requests": len(items),
            "p50_ms": pct(0.5),
            "p95_ms": pct(0.95),
            "error_rate": round(sum(1 for r in items if r[2] >= 500) / len(items), 4) if items else 0,
            **self.counters,
        }


metrics = Metrics()
