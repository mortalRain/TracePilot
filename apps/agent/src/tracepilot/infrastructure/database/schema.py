from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    CHAR,
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from tracepilot.domain.models import RunStatus


class Base(DeclarativeBase):
    pass


class InvestigationRow(Base):
    __tablename__ = "investigations"
    investigation_id: Mapped[UUID] = mapped_column(primary_key=True)
    project_scope: Mapped[str] = mapped_column(String(32))
    target_service: Mapped[str] = mapped_column(String(64))
    symptom_summary: Mapped[str] = mapped_column(Text)
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    window_end: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class RunRow(Base):
    __tablename__ = "runs"
    __table_args__ = (
        UniqueConstraint("investigation_id", "idempotency_key_hash", name="uq_runs_idempotency"),
        CheckConstraint(
            "status IN ('QUEUED','RUNNING','SUCCEEDED','FAILED','BLOCKED')", name="ck_run_status"
        ),
        CheckConstraint("attempt_count >= 0", name="ck_run_attempts"),
        CheckConstraint("model_call_count BETWEEN 0 AND 2", name="ck_run_model_call_budget"),
        CheckConstraint(
            "(status = 'RUNNING') = (lease_owner IS NOT NULL AND lease_expires_at IS NOT NULL)",
            name="ck_run_lease",
        ),
        Index("ix_runs_queue", "status", "created_at", "run_id"),
        Index("ix_runs_expiration", "status", "lease_expires_at"),
        Index("ix_runs_investigation_time", "investigation_id", "created_at"),
    )
    run_id: Mapped[UUID] = mapped_column(primary_key=True)
    investigation_id: Mapped[UUID] = mapped_column(ForeignKey("investigations.investigation_id"))
    status: Mapped[str] = mapped_column(String(16), default=RunStatus.QUEUED)
    idempotency_key_hash: Mapped[str] = mapped_column(String(64))
    request_hash: Mapped[str] = mapped_column(String(64))
    query_budget: Mapped[dict[str, int]] = mapped_column(JSONB)
    correlation_id: Mapped[UUID]
    attempt_count: Mapped[int] = mapped_column(default=0)
    model_call_count: Mapped[int] = mapped_column(server_default="0")
    event_seq: Mapped[int] = mapped_column(default=0)
    lease_owner: Mapped[UUID | None]
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    graph_version: Mapped[str] = mapped_column(String(48))
    result_json: Mapped[dict[str, object] | None] = mapped_column(JSONB)
    error_code: Mapped[str | None] = mapped_column(String(48))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class RunEventRow(Base):
    __tablename__ = "run_events"
    run_id: Mapped[UUID] = mapped_column(ForeignKey("runs.run_id"), primary_key=True)
    seq: Mapped[int] = mapped_column(primary_key=True)
    event_type: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )
    payload: Mapped[dict[str, str | int]] = mapped_column(JSONB)


class EvidenceRow(Base):
    __tablename__ = "evidence_records"
    __table_args__ = (
        UniqueConstraint("run_id", "seq", name="uq_evidence_seq"),
        UniqueConstraint("run_id", "fingerprint", name="uq_evidence_fingerprint"),
        CheckConstraint("seq > 0", name="ck_evidence_seq"),
        CheckConstraint(
            "(source = 'jaeger' AND evidence_type = 'trace') OR "
            "(source = 'prometheus' AND evidence_type = 'metrics') OR "
            "(source = 'loki' AND evidence_type = 'logs')",
            name="ck_evidence_signal",
        ),
        Index("ix_evidence_run_source_seq", "run_id", "source", "seq"),
        Index("ix_evidence_observed_at", "observed_at"),
        Index("ix_evidence_trace_id", "trace_id"),
    )
    evidence_id: Mapped[UUID] = mapped_column(primary_key=True)
    run_id: Mapped[UUID] = mapped_column(ForeignKey("runs.run_id"))
    seq: Mapped[int] = mapped_column(BigInteger)
    source: Mapped[str] = mapped_column(String(16))
    evidence_type: Mapped[str] = mapped_column(String(16))
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    service_name: Mapped[str] = mapped_column(String(64))
    trace_id: Mapped[str | None] = mapped_column(String(32))
    span_id: Mapped[str | None] = mapped_column(String(16))
    fingerprint: Mapped[str] = mapped_column(CHAR(64))
    payload_json: Mapped[dict[str, object]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
