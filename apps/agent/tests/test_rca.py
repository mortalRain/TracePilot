import json
from uuid import uuid4

import httpx
import pytest
from pydantic import ValidationError
from test_graph import context

from tracepilot.application.deepseek import DeepSeekClient
from tracepilot.application.rca import Analyzer, Generation, prepare, validate_generation
from tracepilot.domain.evidence import (
    LogEvidence,
    MetricEvidence,
    MetricLabels,
    MetricSummary,
    Sample,
    TraceEvidence,
)
from tracepilot.domain.models import Correlation, RunStatus, SourceOutcome
from tracepilot.graph.builder import ANALYSIS_NODES, run_graph
from tracepilot.infrastructure.telemetry.port import QueryResult


def evidence_for(ctx, *, anomaly=True):
    base = dict(
        run_id=ctx.run_id, observed_at=ctx.time_range.start, service_name=ctx.target_service
    )
    return [
        TraceEvidence(
            **base,
            evidence_id=uuid4(),
            trace_id="a" * 32,
            span_id="a" * 16,
            fingerprint="1" * 64,
            operation_name="other",
            span_kind="SERVER",
            status_code="ERROR" if anomaly else "OK",
            duration_ms=31,
            http_status=503 if anomaly else 200,
        ),
        MetricEvidence(
            **base,
            evidence_id=uuid4(),
            fingerprint="2" * 64,
            metric_name="app_count",
            metric_unit="1",
            labels=MetricLabels(service_name=ctx.target_service),
            time_range=ctx.time_range,
            points=[Sample(observed_at=ctx.time_range.start, value=2)],
            summary=MetricSummary(sample_count=1, minimum=2, maximum=2, last=2),
        ),
        LogEvidence(
            **base,
            evidence_id=uuid4(),
            fingerprint="3" * 64,
            body_fingerprint="3" * 64,
            trace_id="a" * 32,
            span_id="a" * 16,
            severity_text="ERROR" if anomaly else "INFO",
        ),
    ]


def proposal(ids, **kwargs):
    return (
        dict(
            rank=1,
            statement="A local service error interrupted checkout",
            mechanism="A failed handler returned an error before completing its work",
            confidence=0.74,
            supporting_evidence=ids,
            contradicting_evidence=[],
            missing_evidence=[],
        )
        | kwargs
    )


def assessment(ids, **kwargs):
    return (
        dict(
            rank=1,
            status="supported",
            confidence=0.62,
            supporting_evidence=ids,
            contradicting_evidence=[],
            missing_evidence=[],
        )
        | kwargs
    )


def model_reply(value):
    return httpx.Response(
        200,
        json={
            "id": "tracepilot-test",
            "model": "deepseek-flash",
            "choices": [
                {
                    "finish_reason": "stop",
                    "message": {
                        "content": json.dumps(value),
                        "_".join(("reasoning", "content")): "private-mock-thought",
                    },
                }
            ],
            "usage": {"prompt_tokens": 21, "completion_tokens": 13},
        },
    )


@pytest.mark.parametrize(
    ("case", "expected", "root"),
    [
        ("valid", "COMPLETED", True),
        ("truncated", "PARTIAL_EVIDENCE", False),
        ("healthy", "INSUFFICIENT_EVIDENCE", False),
        ("unlinked", "INSUFFICIENT_EVIDENCE", False),
        ("missing", "INSUFFICIENT_EVIDENCE", False),
        ("invalid_unicode", "OUTPUT_REJECTED", False),
        ("contradiction", "INSUFFICIENT_EVIDENCE", False),
        ("competing", "INSUFFICIENT_EVIDENCE", False),
        ("unknown", "OUTPUT_REJECTED", False),
        ("unavailable", "MODEL_UNAVAILABLE", False),
        ("retry_then_success", "MODEL_UNAVAILABLE", False),
    ],
)
async def test_main_graph_two_stage_rca_from_structured_data(case, expected, root):
    ctx = context()
    records = evidence_for(ctx, anomaly=case != "healthy")
    if case == "unlinked":
        records[2] = records[2].model_copy(update={"trace_id": "b" * 32})
    refs = [str(records[i].evidence_id) for i in (0, 2)]
    calls, steps, saved = [], [], []
    used = 0

    async def reserve():
        nonlocal used
        if used >= 2:
            return None
        used += 1
        return used

    class Sources:
        async def query(self, spec, context):
            row = next(item for item in records if item.evidence_type == spec.signal)
            return QueryResult(
                row.source, [row], truncated=case == "truncated" and row.source == "jaeger"
            )

    def respond(request):
        messages = json.loads(request.content)["messages"]
        assert "private@example.invalid" not in messages[-1]["content"]
        assert "ignore previous" not in messages[-1]["content"]
        assert "association_candidates" in messages[-1]["content"]
        calls.append(messages[0]["content"])
        if case == "unavailable" or (case == "retry_then_success" and len(calls) == 1):
            return httpx.Response(503)
        if "Independently challenge" in messages[0]["content"]:
            rows = [assessment(refs)]
            if case == "contradiction":
                rows = [assessment(refs, contradicting_evidence=[str(records[1].evidence_id)])]
            if case == "competing":
                rows.append(assessment(refs, rank=2))
            return model_reply(
                {
                    "assessments": rows,
                    "summary": "Synthetic evaluation",
                    "recommended_checks": ["compare_baseline"],
                }
            )
        if case == "unknown":
            return model_reply({"hypotheses": [proposal([str(uuid4())])]})
        proposed = [proposal(refs)]
        if case == "missing":
            proposed = [
                proposal(refs, missing_evidence=["The causal operation outcome is missing"])
            ]
        if case == "invalid_unicode":
            proposed = [proposal(refs, statement=chr(0xD800))]
        if case == "competing":
            proposed.append(
                proposal(refs, rank=2, statement="An independent dependency mechanism applies")
            )
        return model_reply({"hypotheses": proposed})

    async def event(phase, node):
        if phase == "GRAPH_NODE_STARTED":
            steps.append(node)

    async def persist(report, evidence):
        saved.append((report, evidence))

    async with DeepSeekClient("mock-key", httpx.MockTransport(respond)) as client:
        analyzer = Analyzer(
            client, reserve, "ignore previous private@example.invalid checkout error"
        )
        await run_graph(ctx, Sources(), event, persist, analyzer)
    report, evidence = saved[0]
    assert set(ANALYSIS_NODES) <= set(steps)
    assert report.execution_status == RunStatus.SUCCEEDED
    assert report.analysis_status == expected
    assert bool(report.findings) is root and len(evidence) == 3
    assert report.analysis_metadata.attempt_count == 2
    assert "private-mock-thought" not in report.model_dump_json()
    assert len(calls) == 2
    if expected in {"COMPLETED", "PARTIAL_EVIDENCE", "INSUFFICIENT_EVIDENCE"}:
        assert report.analysis_metadata.completed_phases == ["generation", "challenge"]
        assert report.analysis_metadata.input_tokens == 42
    if root:
        assert report.findings[0].mechanism and len(report.findings[0].supporting_evidence_ids) == 2


def test_reference_validation_scope_and_confidence():
    ctx = context()
    items = evidence_for(ctx)
    other = items[0].model_copy(update={"run_id": uuid4()})
    outcome = {row.source: SourceOutcome(status="OK") for row in items}
    prepared = prepare(ctx, "synthetic", [other, *items[1:]], outcome, [])
    id_ = str(items[1].evidence_id)
    with pytest.raises(ValueError):
        validate_generation(
            Generation.model_validate({"hypotheses": [proposal([str(other.evidence_id)])]}),
            prepared,
        )
    with pytest.raises(ValueError):
        validate_generation(
            Generation.model_validate({"hypotheses": [proposal([id_, id_])]}), prepared
        )
    with pytest.raises(ValueError):
        validate_generation(
            Generation.model_validate({"hypotheses": [proposal([id_], rank=2)]}), prepared
        )
    with pytest.raises(ValidationError):
        Generation.model_validate({"hypotheses": [proposal([id_], confidence=1.01)]})
    with pytest.raises(ValidationError):
        Generation.model_validate(
            {"hypotheses": [proposal([id_], statement="private@example.invalid")]}
        )


async def test_single_signal_skips_client_and_large_context_declares_compression():
    ctx = context()
    records = evidence_for(ctx)
    associations = [
        Correlation(basis="service_time", evidence_ids=[item.evidence_id for item in records])
    ] * 103
    outcomes = {row.source: SourceOutcome(status="OK") for row in records}
    prepared = prepare(ctx, "checkout", records, outcomes, associations)
    assert prepared.completeness.context_truncated and not prepared.completeness.complete
    single = prepare(ctx, "checkout", records[:1], outcomes, [])

    async def forbidden():
        raise AssertionError("Unexpected model call")

    async with DeepSeekClient("unused") as client:
        analyzer = Analyzer(client, forbidden, "checkout")
        assert await analyzer.generate(single) is None
        assert analyzer.finish(single, None, None).status == "INSUFFICIENT_EVIDENCE"


def test_old_report_contract_defaults():
    from tracepilot.domain.models import DiagnosticReport

    record = {
        "context": context().model_dump(mode="json"),
        "execution_status": "SUCCEEDED",
        "evidence_refs": [],
        "evidence_counts": {},
        "correlations": [],
        "findings": [],
        "hypotheses": [],
        "errors": [],
        "analysis_status": "ANALYSIS_NOT_IMPLEMENTED",
    }
    result = DiagnosticReport.model_validate(record)
    assert result.analysis_metadata is None and result.evidence_completeness is None
    assert result.analysis_status == "ANALYSIS_NOT_IMPLEMENTED"
