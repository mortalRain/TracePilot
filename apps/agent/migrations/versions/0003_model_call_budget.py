"""Keep the per-Run model call budget across lease recovery."""

import sqlalchemy as sa
from alembic import op

revision = "0003_model_call_budget"
down_revision = "0002_evidence_records"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "runs", sa.Column("model_call_count", sa.Integer(), nullable=False, server_default="0")
    )
    op.create_check_constraint(
        "ck_run_model_call_budget", "runs", "model_call_count BETWEEN 0 AND 2"
    )


def downgrade():
    op.drop_constraint("ck_run_model_call_budget", "runs", type_="check")
    op.drop_column("runs", "model_call_count")
