from uuid import uuid4

import pytest
from test_graph import FixtureTelemetryProvider

from tracepilot.domain.models import InvestigationInput, RunInput, RunStatus
from tracepilot.infrastructure.telemetry.port import UnavailableTelemetryProvider
from tracepilot.worker.processor import process_claim

pytestmark = pytest.mark.postgres


@pytest.mark.parametrize("fixture", [True, False])
async def test_worker_persists_graph_and_events(postgres_store, fixture):
    store = postgres_store
    inv = await store.create_investigation(
        InvestigationInput(target_service="ad", symptom_summary="fixture")
    )
    run = await store.submit(inv.investigation_id, "test-worker", RunInput(), uuid4())
    claim = await store.claim()
    assert claim is not None
    provider = FixtureTelemetryProvider() if fixture else UnavailableTelemetryProvider()
    await process_claim(store, claim, provider)
    saved = await store.run(run.run_id)
    expected = RunStatus.SUCCEEDED if fixture else RunStatus.BLOCKED
    assert saved.status == expected and saved.result_json is not None
    assert saved.result_json.analysis_status == "ANALYSIS_NOT_IMPLEMENTED"
    assert saved.result_json.evidence_counts == ({"fixture": 3} if fixture else {})
    assert (await store.investigation(inv.investigation_id)).status == expected
    events = await store.events(run.run_id, 0, 100)
    assert [event.event_type for event in events[:3]] == [
        "RUN_CREATED",
        "RUN_CLAIMED",
        "RUN_STARTED",
    ]
    assert events[-2].event_type == "GRAPH_NODE_COMPLETED"
    assert events[-1].event_type == ("RUN_COMPLETED" if fixture else "RUN_BLOCKED")
    assert sum(event.event_type == "GRAPH_NODE_STARTED" for event in events) == 7
