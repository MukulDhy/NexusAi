"""Chat runs: execute the orchestrator in a worker thread and stream events as SSE.

Cancellation: client disconnect, or POST /runs/{id}/cancel (stored in the DB so it works
across API processes). Results are persisted as an assistant message with the full
evidence payload; usage is metered idempotently per run.
"""

from __future__ import annotations

import json
import logging
import queue
import threading
import time
import uuid
from collections.abc import Iterator
from dataclasses import dataclass

from sqlalchemy import select

from app.ai import brief as briefs, genui, prompts
from app.ai.gateway import GatewayError, RunContext, get_gateway
from app.ai.orchestrator import Orchestrator, build_scope
from app.ai.trace import Trace
from app.db import session_scope
from app.features import is_enabled
from app.models import Conversation, Membership, Message, Organization, Run, utcnow
from app.observability import current_request_id, log_buffer, set_request_id
from app.security.rbac import Perm, has_perm
from app.services.audit import audit
from app.services.plans import record_usage

log = logging.getLogger("nexus.chat")

_cancel_events: dict[uuid.UUID, threading.Event] = {}


@dataclass
class Caller:
    org_id: uuid.UUID
    user_id: uuid.UUID
    email: str
    role: str
    ip: str = ""


def _sse(event: dict) -> str:
    return f"data: {json.dumps(event, default=str)}\n\n"


def build_history(db, conversation_id: uuid.UUID, before: Message | None) -> list[dict]:
    q = select(Message).where(Message.conversation_id == conversation_id).order_by(Message.created_at)
    msgs = db.scalars(q).all()
    out = []
    for m in msgs:
        if before is not None and m.created_at >= before.created_at:
            break
        content, note = m.content, ""
        if m.role == "assistant":
            sqls = [s.get("sql") for s in (m.payload or {}).get("sql", []) if s.get("status") == "ok" and s.get("sql")]
            read_as = (m.payload or {}).get("brief")
            # The planner shortens long messages, so what it needs for follow-ups travels separately.
            note = (f"\n(Understood as: {briefs.describe(read_as)})" if read_as else "") + \
                   (f"\n(SQL used: {' ;; '.join(sqls)[:1200]})" if sqls else "")
            if sqls:
                content += "\n\n(SQL used: " + " ;; ".join(sqls)[:1200] + ")"
        ui = (m.payload or {}).get("ui") or []
        if ui:
            content += "\n\n(Visuals shown: " + ", ".join(f"{b['type']} '{b.get('title', '')}'" for b in ui) + ")"
        out.append({"role": m.role, "content": content, "note": note, "ui": genui.for_history(ui) if ui else ""})
    return out[-10:]


def request_cancel(run_id: uuid.UUID) -> None:
    ev = _cancel_events.get(run_id)
    if ev:
        ev.set()


def stream_answer(caller: Caller, conversation_id: uuid.UUID, user_message_id: uuid.UUID) -> Iterator[str]:
    request_id = current_request_id()
    with session_scope() as db:
        conv = db.get(Conversation, conversation_id)
        user_msg = db.get(Message, user_message_id)
        org = db.get(Organization, caller.org_id)
        question = user_msg.content
        history = build_history(db, conversation_id, user_msg)
        scope = build_scope(db, org, caller.user_id, caller.role, conv.source_ids)
        scope.generate_ui = True
        run = Run(org_id=caller.org_id, user_id=caller.user_id, conversation_id=conversation_id, kind="chat",
                  request_id=request_id)
        db.add(run)
        db.flush()
        run_id = run.id
        ai_settings = (org.settings or {}).get("ai", {})
        is_first = len(history) == 0
        # Prompts, rows and log lines are for people who configure the AI, and only while the panel is switched on.
        traced = has_perm(caller.role, Perm.AI_CONFIGURE) and is_enabled(db, org, "developer_panel")
        source_ids = list(conv.source_ids or [])

    ctx = RunContext(org_id=caller.org_id, run_id=run_id, org_ai_settings=ai_settings, user_id=caller.user_id)
    _cancel_events[run_id] = ctx.cancel
    q: queue.Queue = queue.Queue()
    started = time.perf_counter()

    def emit(evt: dict) -> None:
        q.put(evt)

    if traced:
        ctx.trace = Trace(emit)
        ctx.trace.add("request", "API received the question", {
            "endpoint": f"POST /v1/conversations/{conversation_id}/messages", "request_id": request_id, "run_id": str(run_id),
            "role": caller.role, "question": question, "earlier_messages": len(history),
            "sources": {"chosen": source_ids or "all", "databases": [c["name"] for c in scope.connections],
                        "documents": scope.docs_enabled and scope.has_documents, "web": scope.web_enabled}})

    def worker():
        set_request_id(request_id)
        try:
            result = Orchestrator(scope, ctx, emit).run(question, history)
        except Exception:  # noqa: BLE001
            log.exception("run %s crashed", run_id)
            result = {"content": "Something went wrong while answering. Please try again.",
                      "payload": {"status": "error", "steps": []}, "ttft": None}
        q.put({"type": "_result", "result": result})

    threading.Thread(target=worker, name=f"run-{run_id}", daemon=True).start()
    yield _sse({"type": "run", "run_id": str(run_id)})

    result = None
    last_db_check = time.monotonic()
    try:
        while True:
            try:
                evt = q.get(timeout=0.5)
            except queue.Empty:
                if time.monotonic() - last_db_check > 1.0:
                    last_db_check = time.monotonic()
                    with session_scope() as db:
                        if db.scalar(select(Run.cancel_requested).where(Run.id == run_id)):
                            ctx.cancel.set()
                yield ": keep-alive\n\n"
                continue
            if evt["type"] == "_result":
                result = evt["result"]
                break
            yield _sse(evt)
    except GeneratorExit:
        ctx.cancel.set()  # client went away: stop spending tokens
        raise
    finally:
        _cancel_events.pop(run_id, None)
        if result is None:
            # client disconnected; wait briefly for the worker to observe cancellation
            try:
                evt = q.get(timeout=10)
                while evt["type"] != "_result":
                    evt = q.get(timeout=10)
                result = evt["result"]
            except queue.Empty:
                result = {"content": "Request cancelled.", "payload": {"status": "cancelled", "steps": []}, "ttft": None}
        msg_id = _persist(caller, conversation_id, run_id, result, ctx, started, question, is_first)
        if traced:
            _finish_trace(ctx, msg_id, result, started, request_id)

    while not q.empty():  # entries added after the answer was ready
        evt = q.get_nowait()
        if evt["type"] == "trace":
            yield _sse(evt)
    yield _sse({"type": "done", "message_id": str(msg_id), "content": result["content"], "payload": result["payload"]})


def _finish_trace(ctx: RunContext, msg_id: uuid.UUID, result: dict, started: float, request_id: str) -> None:
    """Close the trace and save it. A failure here must never cost the user their answer."""
    try:
        for r in reversed(log_buffer.query(request_id=request_id, limit=200) if request_id else []):  # already redacted
            ctx.trace.add("log", f"{r['level']} {r['logger']}: {r['msg']}", response={k: v for k, v in r.items() if k != "request_id"},
                          status="error" if r["level"] in ("ERROR", "CRITICAL") else "ok")
        p = result["payload"]
        status = p.get("status", "ok")
        ctx.trace.add("response", "API sent the answer", response={
            "status": status, "intent": p.get("intent"), "total_ms": int((time.perf_counter() - started) * 1000),
            "model_calls": ctx.model_calls, "tokens_in": ctx.tokens_in, "tokens_out": ctx.tokens_out,
            "cost_usd": round(ctx.cost_usd, 6), "message_id": str(msg_id), "answer": result["content"]},
            status="error" if status == "error" else "ok")
        with session_scope() as db:
            db.get(Message, msg_id).trace = ctx.trace.snapshot()
    except Exception:  # noqa: BLE001
        log.exception("could not save the developer trace")


def _persist(caller: Caller, conversation_id, run_id, result, ctx: RunContext, started: float, question: str,
             is_first: bool) -> uuid.UUID:
    payload = result["payload"]
    status = payload.get("status", "ok")
    with session_scope() as db:
        msg = Message(org_id=caller.org_id, conversation_id=conversation_id, role="assistant",
                      content=result["content"], payload=payload, run_id=run_id)
        db.add(msg)
        run = db.get(Run, run_id)
        run.status = {"ok": "succeeded", "cancelled": "cancelled", "error": "failed"}.get(status, "succeeded")
        run.intent = payload.get("intent", "")[:32]
        run.tokens_in, run.tokens_out, run.cost_usd = ctx.tokens_in, ctx.tokens_out, ctx.cost_usd
        run.latency_ms = int((time.perf_counter() - started) * 1000)
        run.ttft_ms = int((result["ttft"] - started) * 1000) if result.get("ttft") else None
        run.finished_at = utcnow()
        if status == "error":
            run.error = result["content"][:500]
        conv = db.get(Conversation, conversation_id)
        conv.updated_at = utcnow()
        if is_first and conv.title == "New conversation":
            conv.title = _title(ctx, question)
        record_usage(db, caller.org_id, "ai_request", 1, ctx.cost_usd, key=f"run:{run_id}")
        audit(db, "ai.query", org_id=caller.org_id, actor_id=caller.user_id, actor_email=caller.email, ip=caller.ip,
              resource_type="run", resource_id=run_id, outcome="success" if status in ("ok", "clarify", "abstained", "no_model") else status,
              details={"intent": payload.get("intent"), "status": status,
                       "queries": [{"connection_id": s.get("connection_id"), "sql": s.get("sql"), "status": s.get("status")}
                                   for s in payload.get("sql", [])],
                       "documents": sorted({c["document_id"] for c in payload.get("citations", [])}),
                       "web": [w["url"] for w in payload.get("web", [])],
                       "cost_usd": round(ctx.cost_usd, 6)})
        db.flush()
        return msg.id


def _title(ctx: RunContext, question: str) -> str:
    fallback = question.strip().split("\n")[0][:60] or "New conversation"
    gw = get_gateway()
    if not gw.enabled_for(ctx):
        return fallback
    try:
        from pydantic import BaseModel

        class T(BaseModel):
            title: str

        return gw.structured(ctx, "title", prompts.TITLE, [{"role": "user", "content": question[:500]}], T).title[:80] or fallback
    except (GatewayError, Exception):  # noqa: BLE001
        return fallback


def caller_role(db, org_id: uuid.UUID, user_id: uuid.UUID) -> str | None:
    m = db.scalar(select(Membership).where(Membership.org_id == org_id, Membership.user_id == user_id))
    return m.role if m else None
