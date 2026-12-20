"""scope evaluation runs to a workspace

Revision ID: 0003_eval_run_org
Revises: 0002_user_ai_keys
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003_eval_run_org"
down_revision: Union[str, Sequence[str], None] = "0002_user_ai_keys"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("eval_runs", sa.Column("org_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.create_foreign_key("fk_eval_runs_org_id", "eval_runs", "organizations", ["org_id"], ["id"], ondelete="CASCADE")
    op.create_index("ix_eval_runs_org_id", "eval_runs", ["org_id"])
    # Backfill: attribute each run to the workspace whose "run_evals" job was executing when it was written.
    # Runs that cannot be attributed stay NULL and are visible to nobody.
    op.execute("""
        UPDATE eval_runs e SET org_id = (
            SELECT j.org_id FROM jobs j
            WHERE j.kind = 'run_evals' AND j.started_at IS NOT NULL AND j.started_at <= e.created_at
              AND (j.finished_at IS NULL OR j.finished_at >= e.created_at)
            ORDER BY j.started_at DESC LIMIT 1)
    """)


def downgrade() -> None:
    op.drop_index("ix_eval_runs_org_id", table_name="eval_runs")
    op.drop_constraint("fk_eval_runs_org_id", "eval_runs", type_="foreignkey")
    op.drop_column("eval_runs", "org_id")
