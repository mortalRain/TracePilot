"""Create the TracePilot investigation and run ledger."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0001_durable_runs"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    tz = sa.DateTime(timezone=True)
    op.create_table(
        "investigations",
        sa.Column("investigation_id", sa.Uuid, primary_key=True),
        sa.Column("project_scope", sa.String(32), nullable=False),
        sa.Column("target_service", sa.String(64), nullable=False),
        sa.Column("symptom_summary", sa.Text, nullable=False),
        sa.Column("window_start", tz, nullable=False),
        sa.Column("window_end", tz, nullable=False),
        sa.Column("created_at", tz, nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", tz, nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "runs",
        sa.Column("run_id", sa.Uuid, primary_key=True),
        sa.Column(
            "investigation_id",
            sa.Uuid,
            sa.ForeignKey("investigations.investigation_id"),
            nullable=False,
        ),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("idempotency_key_hash", sa.String(64), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("query_budget", JSONB, nullable=False),
        sa.Column("correlation_id", sa.Uuid, nullable=False),
        sa.Column("attempt_count", sa.Integer, nullable=False),
        sa.Column("event_seq", sa.Integer, nullable=False),
        sa.Column("lease_owner", sa.Uuid),
        sa.Column("lease_expires_at", tz),
        sa.Column("started_at", tz),
        sa.Column("finished_at", tz),
        sa.Column("graph_version", sa.String(48), nullable=False),
        sa.Column("result_json", JSONB),
        sa.Column("error_code", sa.String(48)),
        sa.Column("created_at", tz, nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("investigation_id", "idempotency_key_hash", name="uq_runs_idempotency"),
        sa.CheckConstraint(
            "status IN ('QUEUED','RUNNING','SUCCEEDED','FAILED','BLOCKED')", name="ck_run_status"
        ),
        sa.CheckConstraint("attempt_count >= 0", name="ck_run_attempts"),
        sa.CheckConstraint(
            "(status = 'RUNNING') = (lease_owner IS NOT NULL AND lease_expires_at IS NOT NULL)",
            name="ck_run_lease",
        ),
    )
    op.create_table(
        "run_events",
        sa.Column("run_id", sa.Uuid, sa.ForeignKey("runs.run_id"), primary_key=True),
        sa.Column("seq", sa.Integer, primary_key=True),
        sa.Column("event_type", sa.String(32), nullable=False),
        sa.Column("created_at", tz, nullable=False, server_default=sa.func.clock_timestamp()),
        sa.Column("payload", JSONB, nullable=False),
    )
    op.create_index("ix_investigations_created_at", "investigations", ["created_at"])
    op.create_index("ix_runs_queue", "runs", ["status", "created_at", "run_id"])
    op.create_index("ix_runs_expiration", "runs", ["status", "lease_expires_at"])
    op.create_index("ix_runs_investigation_time", "runs", ["investigation_id", "created_at"])


def downgrade():
    raise RuntimeError("Downgrade would remove durable run history")
