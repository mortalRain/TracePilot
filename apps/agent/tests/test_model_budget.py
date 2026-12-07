from uuid import uuid4

import pytest
from sqlalchemy import text

from tracepilot.core.errors import LeaseLost
from tracepilot.domain.models import InvestigationInput, RunInput

pytestmark = pytest.mark.postgres


async def test_budget_survives_expired_worker_and_fences_old_owner(postgres_store):
    store = postgres_store
    inv = await store.create_investigation(
        InvestigationInput(target_service="ad", symptom_summary="synthetic")
    )
    run = await store.submit(inv.investigation_id, "model-budget", RunInput(), uuid4())
    old = await store.claim()
    assert old is not None
    assert await store.reserve_model_call(old) == 1
    async with store.sessions.begin() as session:
        await session.execute(
            text(
                "UPDATE runs SET lease_expires_at=clock_timestamp()-interval '1 second' WHERE run_id=:id"
            ),
            {"id": run.run_id},
        )
    reclaimed = await store.claim()
    assert reclaimed is not None and reclaimed.attempt == 2 and reclaimed.model_call_count == 1
    with pytest.raises(LeaseLost):
        await store.reserve_model_call(old)
    assert await store.reserve_model_call(reclaimed) == 2
    assert await store.reserve_model_call(reclaimed) is None
    events = await store.events(run.run_id, 0, 100)
    assert [
        event.payload["ordinal"] for event in events if event.event_type == "MODEL_CALL_RESERVED"
    ] == [1, 2]
