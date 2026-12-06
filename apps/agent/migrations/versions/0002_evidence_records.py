"""Persist normalized three-signal evidence without altering historical runs."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0002_evidence_records"
down_revision = "0001_durable_runs"
branch_labels = None
depends_on = None


def upgrade():
    tz = sa.DateTime(timezone=True)
    op.create_table(
        "evidence_records",
        sa.Column("evidence_id", sa.Uuid, primary_key=True),
        sa.Column("run_id", sa.Uuid, sa.ForeignKey("runs.run_id"), nullable=False),
        sa.Column("seq", sa.BigInteger, nullable=False),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("evidence_type", sa.String(16), nullable=False),
        sa.Column("observed_at", tz, nullable=False),
        sa.Column("service_name", sa.String(64), nullable=False),
        sa.Column("trace_id", sa.String(32)),
        sa.Column("span_id", sa.String(16)),
        sa.Column("fingerprint", sa.CHAR(64), nullable=False),
        sa.Column("payload_json", JSONB, nullable=False),
        sa.Column("created_at", tz, nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("run_id", "seq", name="uq_evidence_seq"),
        sa.UniqueConstraint("run_id", "fingerprint", name="uq_evidence_fingerprint"),
        sa.CheckConstraint("seq > 0", name="ck_evidence_seq"),
        sa.CheckConstraint(
            "(source = 'jaeger' AND evidence_type = 'trace') OR "
            "(source = 'prometheus' AND evidence_type = 'metrics') OR "
            "(source = 'loki' AND evidence_type = 'logs')",
            name="ck_evidence_signal",
        ),
    )
    op.create_index("ix_evidence_run_source_seq", "evidence_records", ["run_id", "source", "seq"])
    op.create_index("ix_evidence_observed_at", "evidence_records", ["observed_at"])
    op.create_index("ix_evidence_trace_id", "evidence_records", ["trace_id"])


def downgrade():
    op.drop_table("evidence_records")
