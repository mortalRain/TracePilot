from datetime import timedelta
from uuid import uuid4

import httpx
import pytest
from pydantic import ValidationError
from test_graph import context

from tracepilot.application.query_policy import plan_for
from tracepilot.domain.evidence import EVIDENCE, LogEvidence, Sample, identity
from tracepilot.domain.models import Evidence, RunStatus
from tracepilot.graph.builder import run_graph
from tracepilot.graph.nodes import correlate_evidence
from tracepilot.infrastructure.telemetry.adapters import MAX_BODY, TelemetryAdapters


def reply(kind, rows):
    return httpx.Response(
        200, json={"status": "success", "data": {"resultType": kind, "result": rows}}
    )


def log_labels():
    return {"service_name": "ad", "service_namespace": "tracepilot", "severity_number": "9"}


@pytest.mark.parametrize(
    ("response", "expected"),
    [
        (
            lambda: httpx.Response(302, headers={"location": "http://invalid/redirect"}),
            "unavailable",
        ),
        (lambda: httpx.Response(503), "unavailable"),
        (lambda: httpx.Response(200, headers={"content-encoding": "gzip"}), "rejected"),
        (lambda: httpx.Response(200, content=b" " * (MAX_BODY + 1)), "truncated"),
        (lambda: httpx.Response(200, json=[]), "rejected"),
        (lambda: reply("unexpected", []), "rejected"),
    ],
)
async def test_http_boundaries(response, expected):
    ctx = context()
    async with TelemetryAdapters(httpx.MockTransport(lambda _: response())) as adapters:
        result = await adapters.query(plan_for(ctx)[2], ctx)
    assert getattr(result, expected)
    assert not result.items


async def test_source_states_and_partial_results():
    ctx = context()
    stamp = str(round((ctx.time_range.start + timedelta(seconds=8)).timestamp() * 1e6) * 1000)
    real = {
        "stream": log_labels(),
        "values": [[stamp, "private"], [stamp, "different private body"]],
    }
    outside = {
        "stream": log_labels() | {"service_namespace": "other"},
        "values": [[stamp, "never saved"]],
    }
    seen = []

    def handler(request):
        if request.url.host == "jaeger":
            return httpx.Response(503)
        if request.url.host == "prometheus":
            return reply(
                "matrix",
                [{"metric": {"service_name": "ad", "service_namespace": "other"}, "values": []}],
            )
        return reply("streams", [real, outside])

    async def event(*_):
        return None

    async def publish(report, evidence):
        seen.append((report, evidence))

    async with TelemetryAdapters(httpx.MockTransport(handler)) as adapters:
        await run_graph(ctx, adapters, event, publish)
    report, evidence = seen[0]
    assert report.execution_status == RunStatus.BLOCKED
    assert {k: v.status for k, v in report.source_results.items()} == {
        "jaeger": "UNAVAILABLE",
        "prometheus": "REJECTED",
        "loki": "REJECTED",
    }
    assert report.source_results["loki"].rejected == 1
    assert len(evidence) == 1 and evidence[0].severity_number == 9
    assert evidence[0].body_fingerprint == evidence[0].fingerprint
    assert "private" not in evidence[0].model_dump_json()


async def test_prometheus_series_bounds_and_non_finite_samples():
    ctx = context()
    spec = plan_for(ctx)[1].model_copy(update={"limit": 1})
    labels = {"service_name": "ad", "service_namespace": "tracepilot"}
    start = ctx.time_range.start.timestamp()
    points = [[start + i, "1"] for i in range(301)]
    rows = [{"metric": labels, "values": points}, {"metric": labels, "values": [[start, "NaN"]]}]
    async with TelemetryAdapters(httpx.MockTransport(lambda _: reply("matrix", rows))) as adapters:
        result = await adapters.query(spec, ctx)
        assert result.truncated and len(result.items) == 1 and len(result.items[0].points) == 300

    async with TelemetryAdapters(
        httpx.MockTransport(lambda _: reply("matrix", rows[1:]))
    ) as adapters:
        result = await adapters.query(spec, ctx)
        assert result.rejected == 5 and not result.items


async def test_jaeger_malformed_summaries_and_failed_details():
    ctx = context()
    spec = plan_for(ctx)[0]

    def handler(request):
        if request.url.path.endswith("trace-summaries"):
            return httpx.Response(
                200,
                json={
                    "summaries": [
                        {"traceId": "https://invalid"},
                        {"traceId": "1" * 32},
                        {"traceId": "2" * 32},
                        {"traceId": "3" * 32},
                        {"traceId": "4" * 32},
                        {"traceId": "5" * 32},
                    ]
                },
            )
        if request.url.path.endswith("1" * 32):
            return httpx.Response(503)
        if request.url.path.endswith("2" * 32):
            return httpx.Response(200, content=b" " * (MAX_BODY + 1))
        if request.url.path.endswith("3" * 32):
            return httpx.Response(200, json={"wrong": []})
        return httpx.Response(200, json={"result": {"resourceSpans": []}})

    async with TelemetryAdapters(httpx.MockTransport(handler)) as adapters:
        result = await adapters.query(spec, ctx)
    assert result.unavailable and result.truncated and result.rejected == 2 and not result.items


def test_public_evidence_is_discriminated_and_finite():
    ctx = context()
    uid, digest = identity(ctx.run_id, "loki", "safe fields")
    log = LogEvidence(
        evidence_id=uid,
        run_id=ctx.run_id,
        observed_at=ctx.time_range.end,
        service_name="ad",
        fingerprint=digest,
        body_fingerprint=digest,
    )
    assert isinstance(EVIDENCE.validate_python(log.model_dump()), LogEvidence)
    for unsafe in (
        {"body": "private"},
        {"source": "fixture"},
        {"trace_id": "?"},
        {"severity_text": "custom log"},
    ):
        with pytest.raises(ValidationError):
            EVIDENCE.validate_python(log.model_dump() | unsafe)
    for non_finite in ("NaN", "Infinity", "-Infinity"):
        with pytest.raises(ValidationError):
            Sample(observed_at=ctx.time_range.start, value=non_finite)
    assert identity(uuid4(), "loki", "safe fields")[1] == digest


def test_service_time_correlation_crosses_bucket_boundary():
    ctx = context()
    observations = [
        Evidence(
            evidence_id=uuid4(),
            run_id=ctx.run_id,
            source="fixture",
            evidence_type=signal,
            observed_at=ctx.time_range.start + timedelta(seconds=offset),
            service_name="ad",
            fingerprint="1" * 64,
            safe_attributes={},
        )
        for offset, signal in ((0, "trace"), (59, "trace"), (61, "logs"))
    ]
    groups = correlate_evidence({"evidence": observations})["correlation_result"]
    assert len(groups) == 1 and set(groups[0].evidence_ids) == {
        item.evidence_id for item in observations[1:]
    }
