import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select, text, update

from tracepilot.core.errors import IdempotencyConflict, LeaseLost
from tracepilot.domain.models import (
    DiagnosticReport,
    InvestigationInput,
    QueryBudget,
    RunInput,
    RunStatus,
)
from tracepilot.infrastructure.database.schema import RunRow

pytestmark = pytest.mark.postgres


async def seed(store, key="synthetic-key"):
    inv = await store.create_investigation(
        InvestigationInput(target_service="ad", symptom_summary="fixture")
    )
    return inv, await store.submit(inv.investigation_id, key, RunInput(), uuid4())


async def test_concurrent_idempotency_and_migration(postgres_store):
    store = postgres_store
    inv = await store.create_investigation(
        InvestigationInput(target_service="ad", symptom_summary="fixture")
    )
    first, second = await asyncio.gather(
        store.submit(inv.investigation_id, "same", RunInput(), uuid4()),
        store.submit(inv.investigation_id, "same", RunInput(), uuid4()),
    )
    assert first.run_id == second.run_id
    assert first.correlation_id == second.correlation_id
    assert [event.event_type for event in await store.events(first.run_id, 0, 10)] == [
        "RUN_CREATED"
    ]
    with pytest.raises(IdempotencyConflict):
        await store.submit(
            inv.investigation_id, "same", RunInput(query_budget=QueryBudget(traces=1)), uuid4()
        )
    async with store.sessions() as session:
        assert (
            await session.scalar(text("SELECT version_num FROM alembic_version"))
            == "0003_model_call_budget"
        )
        assert await session.scalar(text("SELECT to_regclass('evidence_records') IS NOT NULL"))


async def test_two_workers_and_fencing(postgres_store):
    store = postgres_store
    _, first = await seed(store)
    claims = [c for c in await asyncio.gather(store.claim(), store.claim()) if c is not None]
    assert len(claims) == 1
    old = claims[0]
    async with store.sessions.begin() as session:
        await session.execute(
            update(RunRow).values(lease_expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )
    claim = await store.claim()
    assert claim is not None and claim.token != old.token and claim.attempt == 2
    with pytest.raises(LeaseLost):
        await store.heartbeat(old)
    with pytest.raises(LeaseLost):
        await store.fail(old)
    with pytest.raises(LeaseLost):
        await store.record(old, "GRAPH_NODE_STARTED", "validate_scope")
    with pytest.raises(LeaseLost):
        await store.finish(
            old,
            DiagnosticReport(
                context=old.context,
                execution_status=RunStatus.BLOCKED,
                evidence_refs=[],
                evidence_counts={},
                correlations=[],
                findings=[],
                hypotheses=[],
                errors=[],
            ),
        )
    async with store.sessions() as session:
        deadline = await session.scalar(select(RunRow.lease_expires_at))
    await store.heartbeat(claim)
    async with store.sessions() as session:
        renewed = await session.scalar(select(RunRow.lease_expires_at))
    assert deadline is not None and renewed is not None and renewed > deadline
    await store.fail(claim)
    last = await store.claim()
    assert last is not None and last.attempt == 3
    await store.fail(last)
    failed = await store.run(first.run_id)
    assert failed.status == RunStatus.FAILED and failed.finished_at is not None
    assert await store.claim() is None
    events = await store.events(first.run_id, 0, 100)
    assert [e.seq for e in events] == list(range(1, len(events) + 1))
    assert [e.event_type for e in events] == [
        "RUN_CREATED",
        "RUN_CLAIMED",
        "RUN_RETRIED",
        "RUN_CLAIMED",
        "RUN_RETRIED",
        "RUN_CLAIMED",
        "RUN_FAILED",
    ]
