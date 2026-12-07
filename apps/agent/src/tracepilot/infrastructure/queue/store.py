import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tracepilot.core.config import WorkerSettings
from tracepilot.core.errors import IdempotencyConflict, LeaseLost, NotFound
from tracepilot.domain.evidence import EvidenceRecord
from tracepilot.domain.models import (
    GRAPH_VERSION,
    PROJECT_SCOPE,
    DiagnosticReport,
    EventView,
    Investigation,
    InvestigationInput,
    QueryBudget,
    RealSource,
    RunContext,
    RunInput,
    RunStatus,
    RunView,
    TimeRange,
    can_transition,
)
from tracepilot.infrastructure.database.evidence_store import EvidenceStore
from tracepilot.infrastructure.database.schema import InvestigationRow, RunEventRow, RunRow

NodePhase = Literal["GRAPH_NODE_STARTED", "GRAPH_NODE_COMPLETED"]


@dataclass(frozen=True)
class Claim:
    context: RunContext
    token: UUID
    attempt: int
    symptom_summary: str = ""
    model_call_count: int = 0


def append_event(
    session: AsyncSession, row: RunRow, event_type: str, payload: dict[str, str | int]
) -> None:
    row.event_seq += 1
    session.add(
        RunEventRow(run_id=row.run_id, seq=row.event_seq, event_type=event_type, payload=payload)
    )


def transition(row: RunRow, status: RunStatus) -> None:
    if not can_transition(RunStatus(row.status), status):
        raise RuntimeError("Invalid run transition")
    row.status = status


async def db_now(session: AsyncSession) -> datetime:
    now = await session.scalar(select(func.clock_timestamp()))
    if not isinstance(now, datetime):
        raise RuntimeError("Invalid database clock")
    return now


def investigation_view(
    row: InvestigationRow, latest: RunRow | None = None, event_time: datetime | None = None
) -> Investigation:
    return Investigation(
        investigation_id=row.investigation_id,
        project_scope=PROJECT_SCOPE,
        target_service=row.target_service,
        symptom_summary=row.symptom_summary,
        time_range=TimeRange(start=row.window_start, end=row.window_end),
        status=RunStatus(latest.status) if latest else "OPEN",
        created_at=row.created_at,
        updated_at=event_time or row.updated_at,
    )


def scoped_runs():
    return (
        select(RunRow).join(InvestigationRow).where(InvestigationRow.project_scope == PROJECT_SCOPE)
    )


class RunStore:
    def __init__(self, sessions: async_sessionmaker[AsyncSession], settings: WorkerSettings):
        self.sessions = sessions
        self.settings = settings

    async def create_investigation(self, data: InvestigationInput) -> Investigation:
        async with self.sessions.begin() as session:
            row = InvestigationRow(
                investigation_id=uuid4(),
                project_scope=PROJECT_SCOPE,
                target_service=data.target_service,
                symptom_summary=data.symptom_summary,
                window_start=data.time_range.start,
                window_end=data.time_range.end,
            )
            session.add(row)
            await session.flush()
            return investigation_view(row)

    async def investigation(self, investigation_id: UUID) -> Investigation:
        async with self.sessions() as session:
            row = await session.get(InvestigationRow, investigation_id)
            if row is None or row.project_scope != PROJECT_SCOPE:
                raise NotFound
            latest = await session.scalar(
                scoped_runs()
                .where(RunRow.investigation_id == investigation_id)
                .order_by(RunRow.created_at.desc(), RunRow.run_id.desc())
                .limit(1)
            )
            event_time = None
            if latest is not None:
                event_time = await session.scalar(
                    select(RunEventRow.created_at).where(
                        RunEventRow.run_id == latest.run_id,
                        RunEventRow.seq == latest.event_seq,
                    )
                )
            return investigation_view(row, latest, event_time)

    async def submit(
        self, investigation_id: UUID, key: str, data: RunInput, correlation_id: UUID
    ) -> RunView:
        key_hash = hashlib.sha256(key.encode()).hexdigest()
        request_hash = hashlib.sha256(
            json.dumps(data.model_dump(mode="json"), sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        async with self.sessions.begin() as session:
            investigation = await session.get(InvestigationRow, investigation_id)
            if investigation is None or investigation.project_scope != PROJECT_SCOPE:
                raise NotFound
            new_id = await session.scalar(
                insert(RunRow)
                .values(
                    run_id=uuid4(),
                    investigation_id=investigation_id,
                    status=RunStatus.QUEUED,
                    idempotency_key_hash=key_hash,
                    request_hash=request_hash,
                    correlation_id=correlation_id,
                    query_budget=data.query_budget.model_dump(),
                    graph_version=GRAPH_VERSION,
                    attempt_count=0,
                    event_seq=0,
                )
                .on_conflict_do_nothing(constraint="uq_runs_idempotency")
                .returning(RunRow.run_id)
            )
            row = await session.scalar(
                scoped_runs().where(
                    RunRow.investigation_id == investigation_id,
                    RunRow.idempotency_key_hash == key_hash,
                )
            )
            if row is None:
                raise RuntimeError("Run submission missing")
            if row.request_hash != request_hash:
                raise IdempotencyConflict
            if new_id is not None:
                append_event(session, row, "RUN_CREATED", {})
            return RunView.model_validate(row)

    async def run(self, run_id: UUID) -> RunView:
        async with self.sessions() as session:
            row = await session.scalar(scoped_runs().where(RunRow.run_id == run_id))
            if row is None:
                raise NotFound
            return RunView.model_validate(row)

    async def evidence_page(
        self, run_id: UUID, after: int, limit: int, source: RealSource | None
    ) -> list[tuple[int, EvidenceRecord]]:
        async with self.sessions() as session:
            if await session.scalar(scoped_runs().where(RunRow.run_id == run_id)) is None:
                raise NotFound
            return await EvidenceStore.page(session, run_id, after, limit, source)

    async def events(self, run_id: UUID, after: int, limit: int) -> list[EventView]:
        async with self.sessions() as session:
            if await session.scalar(scoped_runs().where(RunRow.run_id == run_id)) is None:
                raise NotFound
            rows = await session.scalars(
                select(RunEventRow)
                .where(RunEventRow.run_id == run_id, RunEventRow.seq > after)
                .order_by(RunEventRow.seq)
                .limit(limit)
            )
            return [EventView.model_validate(row) for row in rows]

    def release(self, session: AsyncSession, row: RunRow, now: datetime, reason: str) -> None:
        row.lease_owner = None
        row.lease_expires_at = None
        if row.attempt_count >= self.settings.max_attempts:
            transition(row, RunStatus.FAILED)
            row.finished_at = now
            row.error_code = reason
            append_event(
                session, row, "RUN_FAILED", {"reason": reason, "attempt": row.attempt_count}
            )
        else:
            transition(row, RunStatus.QUEUED)
            append_event(
                session, row, "RUN_RETRIED", {"reason": reason, "attempt": row.attempt_count}
            )

    async def claim(self) -> Claim | None:
        async with self.sessions.begin() as session:
            expired = await session.scalar(
                scoped_runs()
                .where(
                    RunRow.status == RunStatus.RUNNING,
                    RunRow.lease_expires_at <= func.clock_timestamp(),
                )
                .order_by(RunRow.lease_expires_at, RunRow.run_id)
                .limit(1)
                .with_for_update(of=RunRow, skip_locked=True)
            )
            if expired is not None:
                self.release(session, expired, await db_now(session), "LEASE_EXPIRED")
                await session.flush()
            row = await session.scalar(
                scoped_runs()
                .where(RunRow.status == RunStatus.QUEUED)
                .order_by(RunRow.created_at, RunRow.run_id)
                .limit(1)
                .with_for_update(of=RunRow, skip_locked=True)
            )
            if row is None:
                return None
            investigation = await session.get(InvestigationRow, row.investigation_id)
            if investigation is None:
                raise RuntimeError("Run parent missing")
            now = await db_now(session)
            token = uuid4()
            transition(row, RunStatus.RUNNING)
            row.lease_owner = token
            row.lease_expires_at = now + timedelta(seconds=self.settings.lease_seconds)
            row.attempt_count += 1
            row.started_at = row.started_at or now
            append_event(session, row, "RUN_CLAIMED", {"attempt": row.attempt_count})
            return Claim(
                RunContext(
                    run_id=row.run_id,
                    investigation_id=row.investigation_id,
                    project_scope=PROJECT_SCOPE,
                    target_service=investigation.target_service,
                    time_range=TimeRange(
                        start=investigation.window_start, end=investigation.window_end
                    ),
                    query_budget=QueryBudget.model_validate(row.query_budget),
                    correlation_id=row.correlation_id,
                    graph_version=row.graph_version,
                ),
                token,
                row.attempt_count,
                investigation.symptom_summary,
                row.model_call_count,
            )

    async def owned(self, session: AsyncSession, claim: Claim) -> tuple[RunRow, datetime]:
        row = await session.scalar(
            scoped_runs().where(RunRow.run_id == claim.context.run_id).with_for_update(of=RunRow)
        )
        now = await db_now(session)
        if (
            row is None
            or row.status != RunStatus.RUNNING
            or row.lease_owner != claim.token
            or row.lease_expires_at is None
            or row.lease_expires_at <= now
        ):
            raise LeaseLost
        return row, now

    async def reserve_model_call(self, claim: Claim) -> int | None:
        async with self.sessions.begin() as session:
            row, _ = await self.owned(session, claim)
            if row.model_call_count >= 2:
                return None
            row.model_call_count += 1
            append_event(session, row, "MODEL_CALL_RESERVED", {"ordinal": row.model_call_count})
            return row.model_call_count

    async def heartbeat(self, claim: Claim) -> None:
        async with self.sessions.begin() as session:
            row, now = await self.owned(session, claim)
            row.lease_expires_at = now + timedelta(seconds=self.settings.lease_seconds)

    async def record(
        self, claim: Claim, event: NodePhase | Literal["RUN_STARTED"], node: str = ""
    ) -> None:
        async with self.sessions.begin() as session:
            row, _ = await self.owned(session, claim)
            payload: dict[str, str | int] = {"attempt": claim.attempt}
            if node:
                payload["node"] = node
            append_event(session, row, event, payload)

    async def finish(
        self, claim: Claim, report: DiagnosticReport, evidence: Sequence[EvidenceRecord] = ()
    ) -> None:
        async with self.sessions.begin() as session:
            row, now = await self.owned(session, claim)
            if report.context != claim.context:
                raise RuntimeError("Unexpected report context")
            if (
                report.analysis_metadata is not None
                and report.analysis_metadata.attempt_count != row.model_call_count
            ):
                raise ValueError("Report model usage disagrees with the durable call count")
            EvidenceStore.write(session, report, evidence)
            if evidence:
                await session.flush()
                row, now = await self.owned(session, claim)
            transition(row, report.execution_status)
            row.lease_owner = None
            row.lease_expires_at = None
            row.finished_at = now
            row.result_json = report.model_dump(mode="json")
            row.error_code = report.errors[0] if report.errors else None
            append_event(
                session,
                row,
                "GRAPH_NODE_COMPLETED",
                {"node": "persist_result", "attempt": claim.attempt},
            )
            event = "RUN_BLOCKED" if row.status == RunStatus.BLOCKED else "RUN_COMPLETED"
            append_event(session, row, event, {"attempt": claim.attempt})

    async def fail(self, claim: Claim) -> None:
        async with self.sessions.begin() as session:
            row, now = await self.owned(session, claim)
            self.release(session, row, now, "EXECUTION_ERROR")
