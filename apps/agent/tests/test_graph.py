from uuid import uuid4

import pytest

from tracepilot.domain.models import Evidence, QueryBudget, RunContext, RunStatus, default_window
from tracepilot.graph.builder import NODES, run_graph
from tracepilot.infrastructure.telemetry.port import UnavailableTelemetryProvider


class FixtureTelemetryProvider:
    async def query(self, spec, context):
        return [
            Evidence(
                evidence_id=uuid4(),
                run_id=context.run_id,
                source="fixture",
                evidence_type=spec.signal,
                observed_at=context.time_range.start,
                service_name=spec.service,
                trace_id="1" * 32,
                fingerprint="a" * 64,
                safe_attributes={"sample_count": 1},
            )
        ]


def context():
    return RunContext(
        run_id=uuid4(),
        investigation_id=uuid4(),
        project_scope="tracepilot",
        target_service="ad",
        time_range=default_window(),
        query_budget=QueryBudget(),
        correlation_id=uuid4(),
        graph_version="wp01b4-v1",
    )


@pytest.mark.parametrize("fixture", [True, False])
async def test_graph_traversal(fixture):
    stages, saved = [], []

    async def event(phase, name):
        stages.append((phase, name))

    async def persist(report, evidence):
        assert not evidence
        saved.append(report)

    provider = FixtureTelemetryProvider() if fixture else UnavailableTelemetryProvider()
    await run_graph(context(), provider, event, persist)
    assert [name for phase, name in stages if phase == "GRAPH_NODE_STARTED"] == list(NODES)
    assert len(saved) == 1
    report = saved[0]
    assert report.analysis_status == "ANALYSIS_NOT_IMPLEMENTED"
    assert report.findings == []
    if fixture:
        assert report.execution_status == RunStatus.SUCCEEDED
        assert report.evidence_counts == {"fixture": 3}
        assert len(report.correlations[0].evidence_ids) == 2
        assert all(ref.source == "fixture" for ref in report.evidence_refs)
    else:
        assert report.execution_status == RunStatus.BLOCKED
        assert report.errors == ["TELEMETRY_ADAPTER_UNAVAILABLE"]
