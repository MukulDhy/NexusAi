"""Developer trace of one question: every model call, query, search and server log line, in order.

Entries are streamed to the developer panel while the question runs and saved with the answer. Prompts and rows
are included, so tracing is only on for people who may configure AI (see services/chat.py); otherwise every method
does nothing.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable

MAX_TEXT = 20_000  # characters kept per string
MAX_TOTAL = 1_500_000  # characters kept per question; later entries keep their title and status only
MAX_ROWS = 20


def _clip(v, budget: list[int]):
    if isinstance(v, str):
        v = v.replace("\x00", "")  # PostgreSQL JSON cannot hold NUL
        if len(v) > MAX_TEXT:
            v = f"{v[:MAX_TEXT]}\n… ({len(v) - MAX_TEXT} more characters not kept)"
        if len(v) > budget[0]:
            v = "(not kept: this trace reached its size limit)"
        budget[0] -= len(v)
        return v
    if v is None or isinstance(v, (bool, int, float)):
        return v
    if isinstance(v, dict):
        return {str(k): _clip(x, budget) for k, x in v.items()}
    if isinstance(v, (list, tuple, set)):
        return [_clip(x, budget) for x in v]
    return _clip(str(v), budget)


def from_saved(payload: dict, calls: list, started_at) -> list[dict]:
    """What can still be shown for an answer that was not traced: its saved steps, model usage and queries.
    Prompts, replies and log lines were never kept."""
    budget, out = [MAX_TOTAL], []

    def add(kind: str, title: str, status: str, at_ms: int, ms=None, request=None, response=None) -> None:
        e = {"id": len(out), "kind": kind, "title": title[:200], "status": status, "at_ms": at_ms}
        if ms is not None:
            e["ms"] = ms
        out.append({**e, **{k: _clip(v, budget) for k, v in (("request", request), ("response", response)) if v is not None}})

    for s in payload.get("steps") or []:
        add("step", s.get("label", ""), "error" if s.get("status") == "failed" else "ok", 0, s.get("duration_ms"),
            response={"detail": s["detail"]} if s.get("detail") else None)
    for c in calls:
        end = int((c.created_at - started_at).total_seconds() * 1000) if started_at else 0
        add("ai", f"{c.task} → {c.provider}:{c.model}", "ok" if c.ok else "error", max(0, end - c.latency_ms), c.latency_ms,
            response={"tokens_in": c.tokens_in, "tokens_out": c.tokens_out, "cost_usd": float(c.cost_usd or 0), **({"error": c.error} if c.error else {})})
    for q in payload.get("sql") or []:
        ok = q.get("status") == "ok"
        add("sql", f"{q.get('id')} → {q.get('connection_name')}", "ok" if ok else "error", 0, q.get("duration_ms") or None,
            request={"question": q.get("question"), "generated": q.get("sql") or "(no query was written)"},
            response={"row_count": q.get("row_count"), "columns": q.get("columns"), "rows": (q.get("rows") or [])[:MAX_ROWS]} if ok
            else {"error": q.get("error"), "attempts": q.get("attempts")})
    return out


class Trace:
    def __init__(self, emit: Callable[[dict], None] | None = None):
        self._emit = emit
        self._entries: list[dict] = []
        self._lock = threading.Lock()
        self._t0 = time.perf_counter()
        self._budget = [MAX_TOTAL]

    @property
    def enabled(self) -> bool:
        return self._emit is not None

    def _now(self) -> int:
        return int((time.perf_counter() - self._t0) * 1000)

    def start(self, kind: str, title: str, request=None, status: str = "running") -> int:
        """Open an entry; finish it with end(). Kinds: request, step, ai, sql, docs, web, log, response."""
        if not self.enabled:
            return -1
        with self._lock:
            e = {"id": len(self._entries), "kind": kind, "title": title[:200], "status": status, "at_ms": self._now()}
            if request is not None:
                e["request"] = _clip(request, self._budget)
            self._entries.append(e)
            self._emit({"type": "trace", "entry": dict(e)})
            return e["id"]

    def end(self, entry_id: int, response=None, status: str = "ok") -> None:
        if not self.enabled or entry_id < 0:
            return
        with self._lock:
            e = self._entries[entry_id]
            change = {"status": status, "ms": self._now() - e["at_ms"]}
            if response is not None:
                change["response"] = _clip(response, self._budget)
            e.update(change)
            self._emit({"type": "trace", "entry": {"id": entry_id, **change}})

    def add(self, kind: str, title: str, request=None, response=None, status: str = "ok") -> None:
        """An entry with no duration of its own."""
        if not self.enabled:
            return
        with self._lock:
            e = {"id": len(self._entries), "kind": kind, "title": title[:200], "status": status, "at_ms": self._now()}
            for k, v in (("request", request), ("response", response)):
                if v is not None:
                    e[k] = _clip(v, self._budget)
            self._entries.append(e)
            self._emit({"type": "trace", "entry": dict(e)})

    def snapshot(self) -> list[dict]:
        with self._lock:
            return [{**e, "status": "cancelled"} if e["status"] == "running" else dict(e) for e in self._entries]
