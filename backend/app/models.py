"""ORM models for the metadata store.

Conventions
- Every tenant-owned row carries org_id and every query against it filters by org_id
  (see app.api.deps.TenantContext). Cross-tenant tests live in tests/test_tenancy.py.
- Secrets never live in plain columns: connection credentials are encrypted
  (app.security.crypto) and tokens are stored only as SHA-256 hashes.
- Source-derived data (chunks, schema snapshots) carries its source id and version so
  deleting or revoking a source removes it from retrieval immediately.
"""

import uuid
from datetime import datetime, timezone

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    Boolean,
    Computed,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)


def org_fk() -> Mapped[uuid.UUID]:
    return mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), index=True, nullable=False
    )


def ts(nullable: bool = False, default=utcnow) -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), default=default if not nullable else None, nullable=nullable)


# --------------------------------------------------------------------------------------
# Identity and tenancy
# --------------------------------------------------------------------------------------


class Organization(Base):
    __tablename__ = "organizations"
    id: Mapped[uuid.UUID] = uuid_pk()
    name: Mapped[str] = mapped_column(String(120))
    slug: Mapped[str] = mapped_column(String(80), unique=True)
    plan: Mapped[str] = mapped_column(String(32), default="free")
    # AI settings, feature toggles and budgets (validated by app.schemas.OrgSettings)
    settings: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = ts()
    deleted_at: Mapped[datetime | None] = ts(nullable=True)


class User(Base):
    __tablename__ = "users"
    id: Mapped[uuid.UUID] = uuid_pk()
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True)
    full_name: Mapped[str] = mapped_column(String(120), default="")
    password_hash: Mapped[str] = mapped_column(String(255))
    email_verified_at: Mapped[datetime | None] = ts(nullable=True)
    is_platform_admin: Mapped[bool] = mapped_column(Boolean, default=False)
    failed_logins: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = ts(nullable=True)
    last_org_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = ts()


class Membership(Base):
    __tablename__ = "memberships"
    __table_args__ = (UniqueConstraint("org_id", "user_id"),)
    id: Mapped[uuid.UUID] = uuid_pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    role: Mapped[str] = mapped_column(String(16))  # owner | admin | analyst | viewer
    created_at: Mapped[datetime] = ts()
    user: Mapped[User] = relationship(lazy="joined")


class Invitation(Base):
    __tablename__ = "invitations"
    id: Mapped[uuid.UUID] = uuid_pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    email: Mapped[str] = mapped_column(String(320), index=True)
    role: Mapped[str] = mapped_column(String(16))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    invited_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    expires_at: Mapped[datetime] = ts()
    accepted_at: Mapped[datetime | None] = ts(nullable=True)
    revoked_at: Mapped[datetime | None] = ts(nullable=True)
    created_at: Mapped[datetime] = ts()


class UserSession(Base):
    __tablename__ = "sessions"
    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    active_org_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    user_agent: Mapped[str] = mapped_column(String(300), default="")
    ip: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = ts()
    last_seen_at: Mapped[datetime] = ts()
    expires_at: Mapped[datetime] = ts()
    revoked_at: Mapped[datetime | None] = ts(nullable=True)


class AuthToken(Base):
    """Single-use email verification and password reset tokens (hash only)."""

    __tablename__ = "auth_tokens"
    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    purpose: Mapped[str] = mapped_column(String(16))  # verify | reset
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = ts()
    used_at: Mapped[datetime | None] = ts(nullable=True)
    created_at: Mapped[datetime] = ts()


class EmailOutbox(Base):
    """Outgoing mail. Written in the same transaction as the triggering change (outbox
    pattern) so retries never send twice: the worker marks each row sent exactly once."""

    __tablename__ = "email_outbox"
    id: Mapped[uuid.UUID] = uuid_pk()
    org_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    to_email: Mapped[str] = mapped_column(String(320))
    subject: Mapped[str] = mapped_column(String(300))
    body: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending|sent|failed
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = ts()
    sent_at: Mapped[datetime | None] = ts(nullable=True)


# --------------------------------------------------------------------------------------
# Data sources
# --------------------------------------------------------------------------------------


class Connection(Base):
    __tablename__ = "connections"
    __table_args__ = (UniqueConstraint("org_id", "name"),)
    id: Mapped[uuid.UUID] = uuid_pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    name: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(32))  # postgres | mysql | sqlite | csv
    description: Mapped[str] = mapped_column(Text, default="")
    # Non-secret settings: host, port, database, username, sslmode
    config: Mapped[dict] = mapped_column(JSONB, default=dict)
    secret_encrypted: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    # Allow-list: {"schemas": [...], "tables": {"schema.table": ["col", ...] | ["*"]}}
    allowed: Mapped[dict] = mapped_column(JSONB, default=dict)
    # Roles that may query this source (owner/admin always can)
    access_roles: Mapped[list] = mapped_column(JSONB, default=lambda: ["analyst", "viewer"])
    status: Mapped[str] = mapped_column(String(16), default="active")  # active | disabled
    health: Mapped[str] = mapped_column(String(16), default="unknown")  # ok | error | unknown
    health_message: Mapped[str] = mapped_column(Text, default="")
    last_checked_at: Mapped[datetime | None] = ts(nullable=True)
    last_synced_at: Mapped[datetime | None] = ts(nullable=True)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = ts()


class ConnectionHealthCheck(Base):
    """One connectivity check of a data source (manual check or schema sync). Message is the safe connector error."""

    __tablename__ = "connection_health_checks"
    __table_args__ = (Index("ix_conn_health_conn_time", "connection_id", "checked_at"),)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    org_id: Mapped[uuid.UUID] = org_fk()
    connection_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("connections.id", ondelete="CASCADE"))
    ok: Mapped[bool] = mapped_column(Boolean)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    message: Mapped[str] = mapped_column(String(300), default="")
    source: Mapped[str] = mapped_column(String(16), default="manual")  # manual | sync
    checked_at: Mapped[datetime] = ts()


class SchemaSnapshot(Base):
    __tablename__ = "schema_snapshots"
    __table_args__ = (UniqueConstraint("connection_id", "version"),)
    id: Mapped[uuid.UUID] = uuid_pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    connection_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("connections.id", ondelete="CASCADE"), index=True
    )
    version: Mapped[int] = mapped_column(Integer)
    fingerprint: Mapped[str] = mapped_column(String(64))
    schema: Mapped[dict] = mapped_column(JSONB)  # {"tables": [{name, schema, columns, pk, fks, ...}]}
    diff: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = ts()


class SemanticNote(Base):
    """Admin-provided business descriptions for tables/columns, and glossary metrics
    (e.g. revenue = completed order value minus refunds). Used verbatim in prompts."""

    __tablename__ = "semantic_notes"
    id: Mapped[uuid.UUID] = uuid_pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    connection_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("connections.id", ondelete="CASCADE"), nullable=True, index=True
    )
    kind: Mapped[str] = mapped_column(String(16))  # table | column | metric
    target: Mapped[str] = mapped_column(String(300))  # "schema.table", "schema.table.col", metric name
    description: Mapped[str] = mapped_column(Text)
    sql_hint: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = ts()


# --------------------------------------------------------------------------------------
# Documents and retrieval
# --------------------------------------------------------------------------------------


class Document(Base):
    __tablename__ = "documents"
    id: Mapped[uuid.UUID] = uuid_pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    title: Mapped[str] = mapped_column(String(300))
    filename: Mapped[str] = mapped_column(String(300))
    mime: Mapped[str] = mapped_column(String(120))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    storage_key: Mapped[str] = mapped_column(String(300))
    # uploaded | queued | processing | indexed | failed | cancelled
    status: Mapped[str] = mapped_column(String(16), default="uploaded")
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    lineage_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), default=uuid.uuid4, index=True)
    is_current: Mapped[bool] = mapped_column(Boolean, default=True)
    page_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    chunk_count: Mapped[int] = mapped_column(Integer, default=0)
    access_roles: Mapped[list] = mapped_column(JSONB, default=lambda: ["analyst", "viewer"])
    meta: Mapped[dict] = mapped_column(JSONB, default=dict)
    job_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = ts()
    indexed_at: Mapped[datetime | None] = ts(nullable=True)


class Chunk(Base):
    __tablename__ = "chunks"
    __table_args__ = (Index("ix_chunks_tsv", "tsv", postgresql_using="gin"),)
    id: Mapped[uuid.UUID] = uuid_pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("documents.id", ondelete="CASCADE"), index=True
    )
    ordinal: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    page: Mapped[int | None] = mapped_column(Integer, nullable=True)
    section: Mapped[str] = mapped_column(String(300), default="")
    kind: Mapped[str] = mapped_column(String(16), default="text")  # text | table
    embedding = mapped_column(Vector(), nullable=True)
    embedding_model: Mapped[str] = mapped_column(String(80), default="")
    tsv = mapped_column(TSVECTOR, Computed("to_tsvector('english', coalesce(section,'') || ' ' || text)", persisted=True))


# --------------------------------------------------------------------------------------
# Conversations and AI runs
# --------------------------------------------------------------------------------------


class Conversation(Base):
    __tablename__ = "conversations"
    id: Mapped[uuid.UUID] = uuid_pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    title: Mapped[str] = mapped_column(String(200), default="New conversation")
    source_ids: Mapped[list] = mapped_column(JSONB, default=list)  # pinned sources, [] = auto
    created_at: Mapped[datetime] = ts()
    updated_at: Mapped[datetime] = ts()


class Message(Base):
    __tablename__ = "messages"
    id: Mapped[uuid.UUID] = uuid_pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("conversations.id", ondelete="CASCADE"), index=True
    )
    role: Mapped[str] = mapped_column(String(16))  # user | assistant
    content: Mapped[str] = mapped_column(Text, default="")
    # Assistant artifacts: steps, sql blocks, tables, charts, citations, assumptions,
    # suggestions, status. See app.ai.orchestrator.AnswerPayload.
    payload: Mapped[dict] = mapped_column(JSONB, default=dict)
    run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    # Developer trace (app.ai.trace): large, so only loaded when asked for. Deleted with the message.
    trace: Mapped[list | None] = mapped_column(JSONB, nullable=True, deferred=True)
    feedback: Mapped[int | None] = mapped_column(Integer, nullable=True)  # 1 | -1
    feedback_comment: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = ts()


class Run(Base):
    """One AI execution (chat answer, report generation, research...). Holds the trace."""

    __tablename__ = "runs"
    __table_args__ = (Index("ix_runs_org_started", "org_id", "started_at"),)
    id: Mapped[uuid.UUID] = uuid_pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    kind: Mapped[str] = mapped_column(String(32), default="chat")
    status: Mapped[str] = mapped_column(String(16), default="running")  # running|succeeded|failed|cancelled
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    intent: Mapped[str] = mapped_column(String(32), default="")
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    tokens_in: Mapped[int] = mapped_column(Integer, default=0)
    tokens_out: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ttft_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    request_id: Mapped[str] = mapped_column(String(64), default="", server_default="", index=True)
    started_at: Mapped[datetime] = ts()
    finished_at: Mapped[datetime | None] = ts(nullable=True)


class ToolCall(Base):
    __tablename__ = "tool_calls"
    id: Mapped[uuid.UUID] = uuid_pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("runs.id", ondelete="CASCADE"), index=True
    )
    tool: Mapped[str] = mapped_column(String(32))
    label: Mapped[str] = mapped_column(String(200), default="")
    input: Mapped[dict] = mapped_column(JSONB, default=dict)
    output: Mapped[dict] = mapped_column(JSONB, default=dict)
    status: Mapped[str] = mapped_column(String(16), default="running")
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(48), nullable=True)
    retries: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    started_at: Mapped[datetime] = ts()
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)


class ModelCall(Base):
    __tablename__ = "model_calls"
    id: Mapped[uuid.UUID] = uuid_pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    task: Mapped[str] = mapped_column(String(32))
    provider: Mapped[str] = mapped_column(String(32))
    model: Mapped[str] = mapped_column(String(80))
    prompt_version: Mapped[str] = mapped_column(String(32), default="")
    tokens_in: Mapped[int] = mapped_column(Integer, default=0)
    tokens_out: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    ok: Mapped[bool] = mapped_column(Boolean, default=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = ts()


# --------------------------------------------------------------------------------------
# Background jobs, approvals, automation, notifications
# --------------------------------------------------------------------------------------


class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = (Index("ix_jobs_queue", "status", "run_after"),)
    id: Mapped[uuid.UUID] = uuid_pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    kind: Mapped[str] = mapped_column(String(48))
    title: Mapped[str] = mapped_column(String(200), default="")
    # queued | running | succeeded | failed | cancelled | awaiting_approval
    status: Mapped[str] = mapped_column(String(20), default="queued")
    payload: Mapped[dict] = mapped_column(JSONB, default=dict)
    result: Mapped[dict] = mapped_column(JSONB, default=dict)
    progress: Mapped[int] = mapped_column(Integer, default=0)
    progress_message: Mapped[str] = mapped_column(String(300), default="")
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3)
    idempotency_key: Mapped[str | None] = mapped_column(String(200), unique=True, nullable=True)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    run_after: Mapped[datetime] = ts()
    locked_by: Mapped[str | None] = mapped_column(String(80), nullable=True)
    locked_at: Mapped[datetime | None] = ts(nullable=True)
    request_id: Mapped[str] = mapped_column(String(64), default="", server_default="", index=True)
    # One entry per attempt: {attempt, worker, started_at, finished_at, outcome, error}
    history: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]")
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = ts()
    started_at: Mapped[datetime | None] = ts(nullable=True)
    finished_at: Mapped[datetime | None] = ts(nullable=True)


class Approval(Base):
    __tablename__ = "approvals"
    id: Mapped[uuid.UUID] = uuid_pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    action: Mapped[str] = mapped_column(String(48))  # send_report | activate_automation | export_data
    title: Mapped[str] = mapped_column(String(200))
    reason: Mapped[str] = mapped_column(Text, default="")
    details: Mapped[dict] = mapped_column(JSONB, default=dict)  # information involved
    destination: Mapped[str] = mapped_column(Text, default="")
    risks: Mapped[list] = mapped_column(JSONB, default=list)
    # pending | approved | rejected | expired | cancelled
    status: Mapped[str] = mapped_column(String(16), default="pending")
    requested_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    decided_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    decision_note: Mapped[str] = mapped_column(Text, default="")
    decided_at: Mapped[datetime | None] = ts(nullable=True)
    expires_at: Mapped[datetime] = ts()
    executed_at: Mapped[datetime | None] = ts(nullable=True)
    created_at: Mapped[datetime] = ts()


class Automation(Base):
    __tablename__ = "automations"
    id: Mapped[uuid.UUID] = uuid_pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    name: Mapped[str] = mapped_column(String(160))
    kind: Mapped[str] = mapped_column(String(32))  # report | metric_alert
    schedule: Mapped[str] = mapped_column(String(64))  # cron expression (UTC)
    config: Mapped[dict] = mapped_column(JSONB, default=dict)
    recipients: Mapped[list] = mapped_column(JSONB, default=list)  # user ids (members only)
    notify_email: Mapped[bool] = mapped_column(Boolean, default=False)
    # draft | pending_approval | active | paused
    status: Mapped[str] = mapped_column(String(20), default="draft")
    approval_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    next_run_at: Mapped[datetime | None] = ts(nullable=True)
    last_run_at: Mapped[datetime | None] = ts(nullable=True)
    last_status: Mapped[str] = mapped_column(String(16), default="")
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = ts()


class Notification(Base):
    __tablename__ = "notifications"
    id: Mapped[uuid.UUID] = uuid_pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text, default="")
    link: Mapped[str] = mapped_column(String(300), default="")
    read_at: Mapped[datetime | None] = ts(nullable=True)
    created_at: Mapped[datetime] = ts()


# --------------------------------------------------------------------------------------
# Dashboards and reports
# --------------------------------------------------------------------------------------


class Dashboard(Base):
    __tablename__ = "dashboards"
    id: Mapped[uuid.UUID] = uuid_pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    name: Mapped[str] = mapped_column(String(160))
    description: Mapped[str] = mapped_column(Text, default="")
    visibility: Mapped[str] = mapped_column(String(16), default="private")  # private | org
    date_range: Mapped[dict] = mapped_column(JSONB, default=dict)  # {"start": ..., "end": ...}
    created_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[datetime] = ts()
    updated_at: Mapped[datetime] = ts()
    widgets: Mapped[list["Widget"]] = relationship(
        cascade="all, delete-orphan", order_by="Widget.created_at", lazy="selectin"
    )


class Widget(Base):
    """A saved, re-executable visualization. Values always come from executing `sql`
    against the connection with the viewer's current permissions — never stored AI text."""

    __tablename__ = "widgets"
    id: Mapped[uuid.UUID] = uuid_pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    dashboard_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("dashboards.id", ondelete="CASCADE"), index=True
    )
    title: Mapped[str] = mapped_column(String(200))
    connection_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    sql: Mapped[str] = mapped_column(Text, default="")
    date_column: Mapped[str] = mapped_column(String(120), default="")
    chart: Mapped[dict] = mapped_column(JSONB, default=dict)  # ChartSpec without data
    layout: Mapped[dict] = mapped_column(JSONB, default=dict)  # {x, y, w, h}
    last_result: Mapped[dict] = mapped_column(JSONB, default=dict)
    refreshed_at: Mapped[datetime | None] = ts(nullable=True)
    created_at: Mapped[datetime] = ts()


class Report(Base):
    __tablename__ = "reports"
    id: Mapped[uuid.UUID] = uuid_pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    title: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(32), default="custom")
    prompt: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(16), default="draft")  # generating|draft|failed
    content_md: Mapped[str] = mapped_column(Text, default="")
    artifacts: Mapped[dict] = mapped_column(JSONB, default=dict)  # charts, tables, citations
    visibility: Mapped[str] = mapped_column(String(16), default="private")
    job_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    created_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[datetime] = ts()
    updated_at: Mapped[datetime] = ts()


# --------------------------------------------------------------------------------------
# Usage, billing, audit, evaluation
# --------------------------------------------------------------------------------------


class UsageEvent(Base):
    __tablename__ = "usage_events"
    __table_args__ = (Index("ix_usage_org_metric_time", "org_id", "metric", "created_at"),)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    org_id: Mapped[uuid.UUID] = org_fk()
    metric: Mapped[str] = mapped_column(String(32))  # ai_request | report | tokens | storage_bytes ...
    quantity: Mapped[float] = mapped_column(Float, default=1)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    idempotency_key: Mapped[str | None] = mapped_column(String(200), unique=True, nullable=True)
    created_at: Mapped[datetime] = ts()


class BillingEvent(Base):
    __tablename__ = "billing_events"
    id: Mapped[uuid.UUID] = uuid_pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    kind: Mapped[str] = mapped_column(String(32))  # plan_changed | invoice
    plan: Mapped[str] = mapped_column(String(32))
    amount_cents: Mapped[int] = mapped_column(Integer, default=0)
    description: Mapped[str] = mapped_column(Text, default="")
    idempotency_key: Mapped[str] = mapped_column(String(200), unique=True)
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = ts()


class AuditEvent(Base):
    """Append-only. A database trigger (see migration) rejects UPDATE and DELETE, and each
    row stores a hash chained to the previous row of the same org for tamper evidence."""

    __tablename__ = "audit_events"
    __table_args__ = (Index("ix_audit_org_time", "org_id", "created_at"), Index("ix_audit_request_id", "request_id"))
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    org_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    actor_email: Mapped[str] = mapped_column(String(320), default="")
    action: Mapped[str] = mapped_column(String(64))
    resource_type: Mapped[str] = mapped_column(String(48), default="")
    resource_id: Mapped[str] = mapped_column(String(64), default="")
    outcome: Mapped[str] = mapped_column(String(16), default="success")  # success | denied | failure
    ip: Mapped[str] = mapped_column(String(64), default="")
    request_id: Mapped[str] = mapped_column(String(64), default="")
    details: Mapped[dict] = mapped_column(JSONB, default=dict)
    prev_hash: Mapped[str] = mapped_column(String(64), default="")
    hash: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = ts()


class EvalRun(Base):
    __tablename__ = "eval_runs"
    id: Mapped[uuid.UUID] = uuid_pk()
    org_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), index=True, nullable=True)
    suite: Mapped[str] = mapped_column(String(48))
    dataset_version: Mapped[str] = mapped_column(String(32))
    model_config_label: Mapped[str] = mapped_column(String(200), default="")
    summary: Mapped[dict] = mapped_column(JSONB, default=dict)
    results: Mapped[list] = mapped_column(JSONB, default=list)
    created_at: Mapped[datetime] = ts()


class UserAIKey(Base):
    """A model-provider key that belongs to one user and is used only for that user's own AI requests."""

    __tablename__ = "user_ai_keys"
    __table_args__ = (UniqueConstraint("user_id", "provider"),)
    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), index=True)
    provider: Mapped[str] = mapped_column(String(32))  # anthropic | openai | gemini | groq | openrouter | ollama
    secret_encrypted: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)  # {"api_key": ...}
    key_hint: Mapped[str] = mapped_column(String(16), default="")  # last 4 characters, for display only
    base_url: Mapped[str] = mapped_column(String(500), default="")
    model_fast: Mapped[str] = mapped_column(String(200), default="")
    model_smart: Mapped[str] = mapped_column(String(200), default="")
    is_active: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = ts()
    updated_at: Mapped[datetime] = ts()


class PlatformSetting(Base):
    """Platform-wide key/value settings (e.g. feature-switch overrides set by platform admins)."""

    __tablename__ = "platform_settings"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[dict] = mapped_column(JSONB, default=dict)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    updated_at: Mapped[datetime] = ts()
