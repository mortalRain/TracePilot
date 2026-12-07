import json

import httpx
import pytest
from test_graph import context

from tracepilot.application.query_policy import plan_for
from tracepilot.infrastructure.telemetry.adapters import TelemetryAdapters


def ns(value):
    return str(round(value.timestamp() * 1_000_000) * 1000)


def test_plan_uses_frozen_scoped_service():
    ctx = context().model_copy(update={"target_service": "checkout"})
    assert [item.service for item in plan_for(ctx)] == ["checkout"] * 3
    with pytest.raises(ValueError):
        plan_for(ctx.model_copy(update={"target_service": "loki"}))


async def test_fixed_gets_and_per_source_parsing():
    ctx = context().model_copy(update={"target_service": "checkout"})
    trace, metric, logs = plan_for(ctx)
    trace_id, span_id = "1" * 32, "2" * 16
    timestamp = ns(ctx.time_range.start)
    labels = {"service_name": "checkout", "service_namespace": "tracepilot"}
    requests = []

    def handler(request):
        assert request.method == "GET"
        requests.append((request.url.host, request.url.path))
        if request.url.path == "/api/v3/trace-summaries":
            assert request.url.params["query.serviceName"] == "checkout"
            assert json.loads(request.url.params["query.attributes"]) == {
                "service.namespace": "tracepilot"
            }
            assert request.url.params["query.searchDepth"] == "50"
            return httpx.Response(200, json={"summaries": [{"traceId": trace_id}]})
        if request.url.path == f"/api/v3/traces/{trace_id}":

            def group(namespace):
                return {
                    "resource": {
                        "attributes": [
                            {"key": "service.name", "value": {"stringValue": "checkout"}},
                            {"key": "service.namespace", "value": {"stringValue": namespace}},
                        ]
                    },
                    "scopeSpans": [
                        {
                            "spans": [
                                {
                                    "traceId": trace_id,
                                    "spanId": span_id,
                                    "name": "untrusted@example.invalid",
                                    "startTimeUnixNano": timestamp,
                                    "endTimeUnixNano": str(int(timestamp) + 100_000_000),
                                    "kind": 2,
                                    "status": {"code": 1},
                                }
                            ]
                        }
                    ],
                }

            return httpx.Response(
                200, json={"result": {"resourceSpans": [group("other"), group("tracepilot")]}}
            )
        if request.url.path == "/api/v1/query_range":
            assert (
                'service_namespace="tracepilot",service_name="checkout"'
                in request.url.params["query"]
                or 'service_namespace="tracepilot",job="tracepilot/checkout"'
                in request.url.params["query"]
            )
            assert int(request.url.params["step"]) >= 7
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "data": {
                        "resultType": "matrix",
                        "result": [
                            {"metric": labels, "values": [[ctx.time_range.start.timestamp(), "2"]]}
                        ],
                    },
                },
            )
        assert request.url.path == "/loki/api/v1/query_range"
        assert request.url.params["direction"] == "backward"
        assert (
            request.url.params["query"]
            == '{service_namespace="tracepilot",service_name="checkout"}'
        )
        return httpx.Response(
            200,
            json={
                "status": "success",
                "data": {
                    "resultType": "streams",
                    "result": [
                        {
                            "stream": labels
                            | {
                                "trace_id": trace_id,
                                "span_id": span_id,
                                "severity_text": "INFO",
                            },
                            "values": [[timestamp, "raw secret that must never persist"]],
                        }
                    ],
                },
            },
        )

    async with TelemetryAdapters(httpx.MockTransport(handler)) as adapters:
        traced = await adapters.query(trace, ctx)
        measured = await adapters.query(metric, ctx)
        logged = await adapters.query(logs, ctx)
        assert [item.source for item in traced.items + measured.items + logged.items] == [
            "jaeger",
            "prometheus",
            "prometheus",
            "prometheus",
            "prometheus",
            "prometheus",
            "loki",
        ]
        assert traced.rejected == 1
        assert "untrusted@" not in traced.items[0].model_dump_json()
        assert "raw secret" not in logged.items[0].model_dump_json()
        assert logged.items[0].trace_id == trace_id
        with pytest.raises(ValueError):
            await adapters.query(trace.model_copy(update={"service": "http://invalid"}), ctx)
    assert {host for host, _ in requests} == {"jaeger", "prometheus", "loki"}
