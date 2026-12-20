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
    re.compile(r"(?i)(password|passwd|pwd|secret|api[_-]?key|token|authorization|cookie|session)(\"?\s*[:=]\s*\"?)(?:bearer\s+)?([^\s\",}]+)"),
    re.compile(r"\b([a-z][a-z0-9+.\-]*)://[^:/\s@]+:[^@\s]+@", re.I),
    re.compile(r"sk-[A-Za-z0-9_\-]{16,}"),
    re.compile(r"(?i)bearer\s+[A-Za-z0-9._~+/\-]{8,}=*"),
]
_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")


def redact(text: str) -> str:
    out = text
    out = _SECRET_PATTERNS[0].sub(lambda m: f"{m.group(1)}{m.group(2)}[REDACTED]", out)
    out = _SECRET_PATTERNS[1].sub(lambda m: f"{m.group(1)}://[REDACTED]@", out)
    out = _SECRET_PATTERNS[2].sub("[REDACTED_KEY]", out)
    out = _SECRET_PATTERNS[3].sub("Bearer [REDACTED]", out)
    return out


def redact_pii(text: str) -> str:
    """redact() plus email addresses; used for anything shown in the UI."""
    return _EMAIL.sub("[email]", redact(text))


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


class LogBuffer(logging.Handler):
    """Bounded in-memory ring of recent log records for the platform-admin Logs tab.
    Everything is redacted (secrets and email addresses) before it is stored."""

    def __init__(self, size: int = 2000):
        super().__init__(level=logging.INFO)
        self._lock_ = Lock()
        self.records: deque = deque(maxlen=size)
        self.level_counts: dict[str, int] = defaultdict(int)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            item = {
                "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(record.created)),
                "level": record.levelname,
                "logger": record.name,
                "msg": redact_pii(record.getMessage())[:2000],
                "request_id": current_request_id(),
            }
            if record.exc_info:
                item["exc"] = redact_pii(self.formatException(record.exc_info))[-4000:]
            with self._lock_:
                self.records.append(item)
                self.level_counts[record.levelname] += 1
        except Exception:  # noqa: BLE001 - logging must never raise
            pass

    def query(self, level: str = "", q: str = "", request_id: str = "", logger: str = "", limit: int = 200) -> list[dict]:
        floor = logging.getLevelName(level.upper()) if level else 0
        floor = floor if isinstance(floor, int) else 0
        q = q.lower()
        with self._lock_:
            items = list(self.records)
        out = []
        for it in reversed(items):
            if floor and logging.getLevelName(it["level"]) < floor:
                continue
            if request_id and it["request_id"] != request_id:
                continue
            if logger and not it["logger"].startswith(logger):
                continue
            if q and q not in (it["msg"] + it.get("exc", "")).lower():
                continue
            out.append(it)
            if len(out) >= max(1, min(limit, 1000)):
                break
        return out


log_buffer = LogBuffer()


def install_log_buffer(size: int | None = None) -> LogBuffer:
    root = logging.getLogger()
    if size:
        log_buffer.records = deque(log_buffer.records, maxlen=size)
    if log_buffer not in root.handlers:
        root.addHandler(log_buffer)
    if root.level == logging.NOTSET or root.level > logging.INFO:
        root.setLevel(logging.INFO)
    return log_buffer


def configure_logging(level: str = "INFO", buffer_size: int | None = None) -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level)
    logging.getLogger("httpx").setLevel("WARNING")
    install_log_buffer(buffer_size)


def route_group(path: str) -> str:
    """Collapse a route template to a stable low-cardinality group: /v1/chat/{id}/x -> /v1/chat."""
    parts = [p for p in path.split("/") if p]
    return "/" + "/".join(parts[:2]) if parts else "/"


def _pct(sorted_vals: list[float], p: float):
    return round(sorted_vals[min(len(sorted_vals) - 1, int(len(sorted_vals) * p))], 1) if sorted_vals else None


class Metrics:
    """Rolling in-process request metrics for the monitoring page and the optional /metrics endpoint.
    Counters are cumulative since process start; percentiles use the most recent requests per route group.
    Only route *templates* are recorded (never raw URLs, ids or query strings)."""

    def __init__(self, size: int = 2000, per_group: int = 500):
        self._lock = Lock()
        self._req: deque = deque(maxlen=size)
        self._per_group = per_group
        self._group_lat: dict[str, deque] = defaultdict(lambda: deque(maxlen=per_group))
        self.group_counts: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))  # group -> status class -> n
        self.counters: dict[str, int] = defaultdict(int)
        self.started = time.time()

    def record_request(self, path: str, status: int, ms: float) -> None:
        g = route_group(path)
        with self._lock:
            self._req.append((time.time(), path, status, ms))
            self._group_lat[g].append(ms)
            self.group_counts[g][f"{status // 100}xx"] += 1
            self.counters["requests_total"] += 1
            if status >= 500:
                self.counters["errors_5xx"] += 1
            elif status >= 400:
                self.counters["errors_4xx"] += 1

    def snapshot(self) -> dict:
        with self._lock:
            items = list(self._req)
            counters = dict(self.counters)
        lat = sorted(r[3] for r in items)
        return {
            "uptime_s": int(time.time() - self.started),
            "window_requests": len(items),
            "p50_ms": _pct(lat, 0.5),
            "p95_ms": _pct(lat, 0.95),
            "error_rate": round(sum(1 for r in items if r[2] >= 500) / len(items), 4) if items else 0,
            **counters,
        }

    def groups(self) -> list[dict]:
        with self._lock:
            data = {g: (sorted(v), dict(self.group_counts[g])) for g, v in self._group_lat.items()}
        out = []
        for g, (lat, codes) in data.items():
            total = sum(codes.values())
            out.append({"group": g, "requests": total, "errors_5xx": codes.get("5xx", 0), "errors_4xx": codes.get("4xx", 0),
                        "error_rate": round(codes.get("5xx", 0) / total, 4) if total else 0,
                        "p50_ms": _pct(lat, 0.5), "p95_ms": _pct(lat, 0.95), "max_ms": round(lat[-1], 1) if lat else None})
        return sorted(out, key=lambda r: -r["requests"])


metrics = Metrics()
