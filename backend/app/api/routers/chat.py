"""Conversations and the streaming chat endpoint."""

import uuid

from fastapi import APIRouter
from fastapi.responses import PlainTextResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, or_, select

from app.api.deps import DB, Tenant, get_owned, require, TenantContext
from app.features import feature_gate
from app.api.errors import AppError, NotFound
from app.ai.trace import from_saved
from app.models import Conversation, Message, ModelCall, Run
from app.security.rbac import Perm
from app.services.chat import Caller, request_cancel, stream_answer
from app.services.plans import check_quota

router = APIRouter(prefix="/v1", tags=["chat"], dependencies=[feature_gate("chat")])


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ConvCreate(Strict):
    title: str | None = Field(default=None, max_length=200)
    source_ids: list[str] = Field(default_factory=list, max_length=20)


class ConvUpdate(Strict):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    source_ids: list[str] | None = Field(default=None, max_length=20)


class MessageIn(Strict):
    content: str = Field(min_length=1, max_length=8000)


class FeedbackIn(Strict):
    value: int = Field(ge=-1, le=1)
    comment: str = Field(default="", max_length=2000)


def conv_out(c: Conversation) -> dict:
    return {"id": str(c.id), "title": c.title, "source_ids": c.source_ids, "created_at": c.created_at.isoformat(),
            "updated_at": c.updated_at.isoformat()}


def msg_out(m: Message) -> dict:
    return {"id": str(m.id), "role": m.role, "content": m.content, "payload": m.payload, "feedback": m.feedback,
            "run_id": str(m.run_id) if m.run_id else None, "created_at": m.created_at.isoformat()}


def _own_conv(db, t: Tenant, conv_id: uuid.UUID) -> Conversation:
    c = get_owned(db, Conversation, conv_id, t)
    if c.user_id != t.user_id:  # conversations are private to their author
        raise NotFound("Not found.")
    return c


@router.get("/conversations")
def list_conversations(db: DB, t: TenantContext = require(Perm.CHAT), q: str | None = None):
    query = select(Conversation).where(Conversation.org_id == t.org_id, Conversation.user_id == t.user_id)
    if q:
        sub = select(Message.conversation_id).where(Message.org_id == t.org_id, Message.content.ilike(f"%{q}%"))
        query = query.where(or_(Conversation.title.ilike(f"%{q}%"), Conversation.id.in_(sub)))
    rows = db.scalars(query.order_by(Conversation.updated_at.desc()).limit(200)).all()
    return [conv_out(c) for c in rows]


@router.post("/conversations", status_code=201)
def create_conversation(body: ConvCreate, db: DB, t: TenantContext = require(Perm.CHAT)):
    c = Conversation(org_id=t.org_id, user_id=t.user_id, title=body.title or "New conversation", source_ids=body.source_ids)
    db.add(c)
    db.flush()
    return conv_out(c)


@router.get("/conversations/{conv_id}")
def get_conversation(conv_id: uuid.UUID, db: DB, t: TenantContext = require(Perm.CHAT)):
    c = _own_conv(db, t, conv_id)
    msgs = db.scalars(select(Message).where(Message.conversation_id == c.id).order_by(Message.created_at)).all()
    return {**conv_out(c), "messages": [msg_out(m) for m in msgs]}


@router.patch("/conversations/{conv_id}")
def update_conversation(conv_id: uuid.UUID, body: ConvUpdate, db: DB, t: TenantContext = require(Perm.CHAT)):
    c = _own_conv(db, t, conv_id)
    if body.title is not None:
        c.title = body.title
    if body.source_ids is not None:
        c.source_ids = body.source_ids
    return conv_out(c)


@router.delete("/conversations/{conv_id}")
def delete_conversation(conv_id: uuid.UUID, db: DB, t: TenantContext = require(Perm.CHAT)):
    c = _own_conv(db, t, conv_id)
    db.delete(c)
    return {"ok": True}


def _start_stream(db, t: Tenant, conv: Conversation, user_msg: Message) -> StreamingResponse:
    db.commit()  # the worker thread reads the message with its own session
    caller = Caller(org_id=t.org_id, user_id=t.user_id, email=t.user.email, role=t.role, ip=t.ip)
    return StreamingResponse(stream_answer(caller, conv.id, user_msg.id), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.post("/conversations/{conv_id}/messages")
def send_message(conv_id: uuid.UUID, body: MessageIn, db: DB, t: TenantContext = require(Perm.CHAT)):
    conv = _own_conv(db, t, conv_id)
    check_quota(db, t.org, "ai_requests")
    m = Message(org_id=t.org_id, conversation_id=conv.id, role="user", content=body.content)
    db.add(m)
    db.flush()
    return _start_stream(db, t, conv, m)


@router.post("/conversations/{conv_id}/messages/{msg_id}/edit")
def edit_message(conv_id: uuid.UUID, msg_id: uuid.UUID, body: MessageIn, db: DB, t: TenantContext = require(Perm.CHAT)):
    """Edit a previous question: later messages are discarded and the answer regenerated."""
    conv = _own_conv(db, t, conv_id)
    m = get_owned(db, Message, msg_id, t)
    if m.conversation_id != conv.id or m.role != "user":
        raise NotFound("Not found.")
    check_quota(db, t.org, "ai_requests")
    db.execute(delete(Message).where(Message.conversation_id == conv.id, Message.created_at > m.created_at))
    m.content = body.content
    return _start_stream(db, t, conv, m)


@router.post("/conversations/{conv_id}/regenerate")
def regenerate(conv_id: uuid.UUID, db: DB, t: TenantContext = require(Perm.CHAT)):
    conv = _own_conv(db, t, conv_id)
    last_user = db.scalar(select(Message).where(Message.conversation_id == conv.id, Message.role == "user")
                          .order_by(Message.created_at.desc()).limit(1))
    if not last_user:
        raise AppError("Nothing to regenerate.", code="invalid_state", status=409)
    check_quota(db, t.org, "ai_requests")
    db.execute(delete(Message).where(Message.conversation_id == conv.id, Message.created_at > last_user.created_at))
    return _start_stream(db, t, conv, last_user)


@router.post("/runs/{run_id}/cancel")
def cancel_run(run_id: uuid.UUID, db: DB, t: TenantContext = require(Perm.CHAT)):
    run = get_owned(db, Run, run_id, t)
    if run.user_id != t.user_id:
        raise NotFound("Not found.")
    run.cancel_requested = True
    request_cancel(run_id)
    return {"ok": True}


@router.post("/messages/{msg_id}/feedback")
def feedback(msg_id: uuid.UUID, body: FeedbackIn, db: DB, t: TenantContext = require(Perm.CHAT)):
    m = get_owned(db, Message, msg_id, t)
    _own_conv(db, t, m.conversation_id)
    m.feedback = body.value or None
    m.feedback_comment = body.comment
    return {"ok": True}


@router.get("/messages/{msg_id}/trace", dependencies=[feature_gate("developer_panel")])
def message_trace(msg_id: uuid.UUID, db: DB, t: TenantContext = require(Perm.AI_CONFIGURE)):
    """What happened behind one of the caller's own answers. `partial` when it was answered without tracing."""
    m = get_owned(db, Message, msg_id, t)
    _own_conv(db, t, m.conversation_id)
    if m.trace is not None:
        return {"entries": m.trace, "partial": False}
    run = db.get(Run, m.run_id) if m.run_id else None
    calls = db.scalars(select(ModelCall).where(ModelCall.org_id == t.org_id, ModelCall.run_id == run.id)
                       .order_by(ModelCall.created_at)).all() if run else []
    return {"entries": from_saved(m.payload or {}, calls, run.started_at if run else None), "partial": True}


@router.get("/messages/{msg_id}/export", response_class=PlainTextResponse, dependencies=[feature_gate("exports")])
def export_message(msg_id: uuid.UUID, db: DB, t: TenantContext = require(Perm.CHAT)):
    m = get_owned(db, Message, msg_id, t)
    _own_conv(db, t, m.conversation_id)
    p = m.payload or {}
    parts = [m.content]
    for q in p.get("sql", []):
        if q.get("status") == "ok":
            parts.append(f"\n### [{q['id']}] {q['question']}\n\n```sql\n{q['sql']}\n```\n")
            cols = q["columns"]
            parts.append("| " + " | ".join(cols) + " |\n|" + "---|" * len(cols))
            for r in q["rows"][:50]:
                parts.append("| " + " | ".join("" if v is None else str(v) for v in r) + " |")
    if p.get("citations"):
        parts.append("\n### Sources")
        for c in p["citations"]:
            parts.append(f"- [{c['id']}] {c['title']}" + (f", p. {c['page']}" if c.get("page") else "") + f" — {c['section']}")
    for w in p.get("web", []):
        parts.append(f"- [{w['id']}] {w['title']} — {w['url']} (accessed {w['accessed_at']})")
    return "\n".join(parts)
