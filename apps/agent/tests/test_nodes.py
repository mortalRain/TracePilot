from datetime import timedelta
from uuid import uuid4

import pytest
from pydantic import ValidationError
from test_graph import FixtureTelemetryProvider, context

from tracepilot.domain.models import Evidence, Finding, RunStatus
from tracepilot.graph.nodes import (
    build_evidence_summary,
    check_evidence,
    collect_evidence,
    correlate_evidence,
    normalize_evidence,
    plan_investigation,
    result_for,
    validate_scope,
)
from tracepilot.graph.state import GraphState


async def test_nodes_normalize_and_correlate():
    ctx = context()
    state: GraphState = {
        "run_id": ctx.run_id,
        "investigation_id": ctx.investigation_id,
        "request_context": ctx,
        "errors": [],
    }
    state.update(validate_scope(state))
    assert state["execution_status"] == RunStatus.RUNNING
    state.update(plan_investigation(state))
    assert [spec.limit for spec in state["investigation_plan"]] == [50, 100, 200]
    state.update(await collect_evidence(state, FixtureTelemetryProvider()))
    state.update(normalize_evidence(state))
    state.update(correlate_evidence(state))
    state.update(build_evidence_summary(state))
    result = result_for(state)
    ids = {item.evidence_id for item in state["evidence"]}
    assert {ref.evidence_id for ref in result.evidence_refs} == ids
    by_basis = {item.basis: set(item.evidence_ids) for item in result.correlations}
    assert by_basis["service_time"] == ids
    assert by_basis["trace_id"] == {
        item.evidence_id for item in state["evidence"] if item.evidence_type != "metrics"
    }
    assert {item.basis for item in result.correlations} == {"trace_id", "service_time"}
    wrong = state.copy()
    wrong["run_id"] = uuid4()
    with pytest.raises(ValueError):
        validate_scope(wrong)
    with pytest.raises(ValueError):
        normalize_evidence({"evidence": [state["evidence"][0]] * 2})


async def test_provider_contracts_fail_closed():
    ctx = context()
    query = plan_investigation({"request_context": ctx})["investigation_plan"][0]
    item = (await FixtureTelemetryProvider().query(query, ctx))[0]
    for alteration in [
        {"run_id": uuid4()},
        {"service_name": "payment"},
        {"evidence_type": "logs"},
        {"observed_at": ctx.time_range.start - timedelta(seconds=1)},
    ]:
        with pytest.raises(ValueError):
            check_evidence(query, ctx.run_id, [item.model_copy(update=alteration)])
    with pytest.raises(ValueError):
        check_evidence(query, ctx.run_id, [item] * (query.limit + 1))
    with pytest.raises(ValidationError):
        Evidence.model_validate(item.model_dump() | {"safe_attributes": {"raw_body": "fixture"}})
    with pytest.raises(ValidationError):
        Evidence.model_validate(
            item.model_dump() | {"safe_attributes": {"duration_ms": float("inf")}}
        )
    with pytest.raises(ValidationError):
        Finding(
            finding_id=uuid4(),
            run_id=ctx.run_id,
            category="root_cause",
            severity="info",
            confidence=1,
            summary="synthetic",
            supporting_evidence_ids=[],
            contradicting_evidence_ids=[],
        )
