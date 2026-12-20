"""request ids on runs/jobs, job attempt history, tool-call error codes, connection health history

Revision ID: 0005_observability
Revises: 0004_platform_settings
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005_observability"
down_revision: Union[str, Sequence[str], None] = "0004_platform_settings"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("runs", sa.Column("request_id", sa.String(64), nullable=False, server_default=""))
    op.create_index("ix_runs_request_id", "runs", ["request_id"])
    op.create_index("ix_runs_org_started", "runs", ["org_id", "started_at"])
    op.create_index("ix_audit_request_id", "audit_events", ["request_id"])
    op.add_column("jobs", sa.Column("request_id", sa.String(64), nullable=False, server_default=""))
    op.add_column("jobs", sa.Column("history", postgresql.JSONB(), nullable=False, server_default="[]"))
    op.create_index("ix_jobs_request_id", "jobs", ["request_id"])
    op.add_column("tool_calls", sa.Column("error_code", sa.String(48), nullable=True))
    op.add_column("tool_calls", sa.Column("retries", sa.Integer(), nullable=False, server_default="0"))
    op.create_table(
        "connection_health_checks",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("org_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("connection_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("connections.id", ondelete="CASCADE"), nullable=False),
        sa.Column("ok", sa.Boolean(), nullable=False),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column("message", sa.String(300), nullable=False, server_default=""),
        sa.Column("source", sa.String(16), nullable=False, server_default="manual"),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("ix_connection_health_checks_org_id", "connection_health_checks", ["org_id"])
    op.create_index("ix_conn_health_conn_time", "connection_health_checks", ["connection_id", "checked_at"])


def downgrade() -> None:
    op.drop_index("ix_audit_request_id", "audit_events")
    op.drop_table("connection_health_checks")
    op.drop_column("tool_calls", "retries")
    op.drop_column("tool_calls", "error_code")
    op.drop_index("ix_jobs_request_id", "jobs")
    op.drop_column("jobs", "history")
    op.drop_column("jobs", "request_id")
    op.drop_index("ix_runs_org_started", "runs")
    op.drop_index("ix_runs_request_id", "runs")
    op.drop_column("runs", "request_id")
