"""per-user AI provider keys

Revision ID: 0002_user_ai_keys
Revises: 78a5638cd70d
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002_user_ai_keys"
down_revision: Union[str, Sequence[str], None] = "78a5638cd70d"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "user_ai_keys",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("provider", sa.String(32), nullable=False),
        sa.Column("secret_encrypted", sa.LargeBinary(), nullable=True),
        sa.Column("key_hint", sa.String(16), nullable=False, server_default=""),
        sa.Column("base_url", sa.String(500), nullable=False, server_default=""),
        sa.Column("model_fast", sa.String(200), nullable=False, server_default=""),
        sa.Column("model_smart", sa.String(200), nullable=False, server_default=""),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("user_id", "provider"),
    )
    op.create_index("ix_user_ai_keys_user_id", "user_ai_keys", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_user_ai_keys_user_id", table_name="user_ai_keys")
    op.drop_table("user_ai_keys")
