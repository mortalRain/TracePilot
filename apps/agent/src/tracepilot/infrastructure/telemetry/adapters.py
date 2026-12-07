import asyncio
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from math import ceil
from typing import Any, Literal, cast
from uuid import UUID

import httpx

from tracepilot.domain.evidence import (
    LogEvidence,
    MetricEvidence,
    MetricLabels,
    MetricName,
    MetricSummary,
    Operation,
    Sample,
    Severity,
    SpanKind,
    SpanStatus,
    TraceEvidence,
    from_unix_ns,
    identity,
)
from tracepilot.domain.models import OBSERVABLE_SERVICES, PROJECT_SCOPE, RunContext, Source
from tracepilot.infrastructure.telemetry.port import QueryResult, QuerySpec
from tracepilot.infrastructure.telemetry.quality import select_spans, structured_log_fields

MAX_BODY = 2 * 2**20
MAX_SPANS = 500
SPANS_PER_TRACE = 50
DETAIL_CONCURRENCY = 5
TIMEOUT_SECONDS = 5.0
TRACE_ID = re.compile(r"(?!0{32})[a-f0-9]{32}")
SPAN_ID = re.compile(r"(?!0{16})[a-f0-9]{16}")
Json = dict[str, Any]


class BodyLimit(Exception):
    pass


class FixedClient:
    def __init__(self, client: httpx.AsyncClient):
        self.client = client

    async def get(self, url: str, params: dict[str, str | int] | None = None) -> Json:
        async with (
            asyncio.timeout(TIMEOUT_SECONDS),
            self.client.stream("GET", url, params=params) as response,
        ):
            response.raise_for_status()
            if response.headers.get("content-encoding", "identity").lower() != "identity":
                raise ValueError("Compressed telemetry response was not requested")
            data = bytearray()
            async for chunk in response.aiter_bytes(chunk_size=65536):
                if len(data) + len(chunk) > MAX_BODY:
                    raise BodyLimit
                data.extend(chunk)
        result = json.loads(data)
        if not isinstance(result, dict):
            raise ValueError("Expected telemetry response object")
        return result


def known_id(value: object, pattern: re.Pattern[str]) -> str | None:
    return value if isinstance(value, str) and pattern.fullmatch(value) else None


def matrix_rows(payload: Json, result_type: str) -> list[Json]:
    if payload["status"] != "success" or payload["data"]["resultType"] != result_type:
        raise ValueError("Unexpected telemetry result type")
    rows = payload["data"]["result"]
    if not isinstance(rows, list):
        raise ValueError("Expected telemetry result list")
    return rows


def scoped_labels(labels: Json, spec: QuerySpec) -> bool:
    return (
        labels.get("service_namespace") == PROJECT_SCOPE
        and labels.get("service_name") == spec.service
    )


SPAN_KINDS = ("UNSPECIFIED", "INTERNAL", "SERVER", "CLIENT", "PRODUCER", "CONSUMER")
SPAN_STATUSES = ("UNSET", "OK", "ERROR")


def enum_name(value: object, names: tuple[str, ...], prefix: str) -> str:
    if type(value) is int and 0 <= value < len(names):
        return names[value]
    if isinstance(value, str) and value.startswith(prefix) and value.removeprefix(prefix) in names:
        return value.removeprefix(prefix)
    raise ValueError("Unsupported OTLP enum")


def operation(raw: object) -> Operation:
    if raw in (
        "/oteldemo.CheckoutService/PlaceOrder",
        "oteldemo.CheckoutService/PlaceOrder",
        "CheckoutService/PlaceOrder",
    ):
        return "CheckoutService/PlaceOrder"
    if raw in ("GET", "POST", "PUT", "DELETE"):
        return cast(Operation, "HTTP " + str(raw))
    return "other"


class JaegerAdapter:
    BASE = "http://jaeger:16686/api/v3"

    def __init__(self, http: FixedClient):
        self.http = http

    @staticmethod
    def parameters(spec: QuerySpec) -> dict[str, str | int]:
        return {
            "query.serviceName": spec.service,
            "query.attributes": json.dumps(
                {"service.namespace": PROJECT_SCOPE}, separators=(",", ":")
            ),
            "query.startTimeMin": spec.time_range.start.isoformat(),
            "query.startTimeMax": spec.time_range.end.isoformat(),
            "query.searchDepth": spec.limit,
            "query.rawTraces": "true",
        }

    async def query(self, spec: QuerySpec, context: RunContext) -> QueryResult:
        result = QueryResult("jaeger")
        info = await self.http.get(self.BASE + "/trace-summaries", self.parameters(spec))
        if set(info) - {"summaries"}:
            raise ValueError("Unexpected Jaeger summary response")
        summaries = info.get("summaries", [])
        if not isinstance(summaries, list):
            raise ValueError("Invalid Jaeger summaries")
        result.truncated = len(summaries) >= spec.limit
        found: list[str] = []
        for row in summaries[: spec.limit]:
            trace_id = known_id(row.get("traceId"), TRACE_ID)
            if trace_id is None:
                result.rejected += 1
            elif trace_id not in found:
                found.append(trace_id)
        selected: list[TraceEvidence] = []
        for offset in range(0, len(found), DETAIL_CONCURRENCY):
            details = await asyncio.gather(
                *[
                    self.detail(trace_id, spec, context.run_id)
                    for trace_id in found[offset : offset + DETAIL_CONCURRENCY]
                ]
            )
            for detail in details:
                spans = selected + [
                    item for item in detail.items if isinstance(item, TraceEvidence)
                ]
                selected = select_spans(spans, spec.service, MAX_SPANS)
                result.rejected += detail.rejected
                result.truncated |= detail.truncated or len(spans) > MAX_SPANS
                result.unavailable |= detail.unavailable
        result.items.extend(selected)
        return result

    async def detail(self, trace_id: str, spec: QuerySpec, run_id: UUID) -> QueryResult:
        result = QueryResult("jaeger")
        try:
            stop = spec.time_range.end
            response = await self.http.get(
                f"{self.BASE}/traces/{trace_id}",
                {
                    "rawTraces": "true",
                    "startTime": spec.time_range.start.isoformat(),
                    "endTime": stop.isoformat(),
                },
            )
            groups = response["result"]["resourceSpans"]
            parsed: list[TraceEvidence] = []
            target_present = False
            for group in groups:
                attributes = {
                    item["key"]: item["value"].get("stringValue")
                    for item in group["resource"].get("attributes", [])
                }
                service = attributes.get("service.name")
                good_scope = (
                    attributes.get("service.namespace") == PROJECT_SCOPE
                    and service in OBSERVABLE_SERVICES
                )
                for scope in group["scopeSpans"]:
                    for span in scope["spans"]:
                        if not good_scope:
                            result.rejected += 1
                            continue
                        try:
                            if span.get("traceId") != trace_id:
                                raise ValueError("Trace identity mismatch")
                            start = from_unix_ns(span["startTimeUnixNano"])
                            if not spec.time_range.start <= start < stop:
                                result.rejected += 1
                                continue
                            span_id = known_id(span.get("spanId"), SPAN_ID)
                            if span_id is None:
                                raise ValueError("Malformed span ID")
                            end_ns = int(span["endTimeUnixNano"])
                            if from_unix_ns(end_ns) > stop:
                                raise ValueError("Span ends outside the investigation window")
                            duration = (end_ns - int(span["startTimeUnixNano"])) / 1e6
                            if duration < 0:
                                raise ValueError("Span end precedes start")
                            http_status = next(
                                (
                                    int(value["value"]["intValue"])
                                    for value in span.get("attributes", [])
                                    if value["key"]
                                    in {"http.response.status_code", "http.status_code"}
                                    and "intValue" in value["value"]
                                ),
                                None,
                            )
                            kind = enum_name(span.get("kind", 0), SPAN_KINDS, "SPAN_KIND_")
                            status = enum_name(
                                span.get("status", {}).get("code", 0), SPAN_STATUSES, "STATUS_CODE_"
                            )
                            evidence_id, fingerprint = identity(run_id, "jaeger", trace_id, span_id)
                            parsed.append(
                                TraceEvidence(
                                    evidence_id=evidence_id,
                                    run_id=run_id,
                                    fingerprint=fingerprint,
                                    observed_at=start,
                                    service_name=str(service),
                                    trace_id=trace_id,
                                    span_id=span_id,
                                    parent_span_id=known_id(span.get("parentSpanId"), SPAN_ID),
                                    operation_name=operation(span.get("name")),
                                    span_kind=cast(SpanKind, kind),
                                    status_code=cast(SpanStatus, status),
                                    duration_ms=duration,
                                    http_status=http_status,
                                )
                            )
                            target_present |= service == spec.service
                        except (KeyError, TypeError, ValueError, OverflowError):
                            result.rejected += 1
            if target_present:
                result.truncated = len(parsed) > SPANS_PER_TRACE
                result.items.extend(select_spans(parsed, spec.service, SPANS_PER_TRACE))
            elif parsed:
                result.rejected += len(parsed)
        except BodyLimit:
            result.truncated = True
        except (httpx.HTTPError, TimeoutError):
            result.unavailable = True
        except (KeyError, TypeError, ValueError, AttributeError):
            result.rejected += 1
        return result


@dataclass(frozen=True)
class MetricQuery:
    name: MetricName
    unit: Literal["1/s", "s", "1"]
    expression: str
    rate_window_seconds: int = 0


class PrometheusAdapter:
    URL = "http://prometheus:9090/api/v1/query_range"

    def __init__(self, http: FixedClient):
        self.http = http

    @staticmethod
    def catalog(service: str) -> list[MetricQuery]:
        selector = f'service_namespace="tracepilot",service_name="{service}"'
        inbound = f'{selector},span_kind="SPAN_KIND_SERVER"'
        calls = "traces_span_metrics_calls_total"
        rate = f"sum by (service_namespace,service_name) (rate({calls}{{{inbound}}}[2m]))"
        errors = f'sum by (service_namespace,service_name) (rate({calls}{{{inbound},status_code="STATUS_CODE_ERROR"}}[2m]))'
        bucket = "traces_span_metrics_duration_seconds_bucket"
        result = [
            MetricQuery("request_rate", "1/s", rate, 120),
            MetricQuery("error_rate", "1/s", errors, 120),
            MetricQuery(
                "p95_latency",
                "s",
                f"histogram_quantile(0.95,sum by (service_namespace,service_name,le) "
                f"(rate({bucket}{{{inbound}}}[2m]))) and on (service_namespace,service_name) ({rate} > 0)",
                120,
            ),
            MetricQuery(
                "app_count", "1", f"sum by (service_namespace,service_name) ({calls}{{{selector}}})"
            ),
        ]
        if service == "checkout":
            result.append(
                MetricQuery(
                    "checkout_rpc_count",
                    "1",
                    'label_replace(sum by (service_namespace,job) (rpc_server_call_duration_seconds_count{service_namespace="tracepilot",job="tracepilot/checkout"}),"service_name","checkout","job","tracepilot/checkout")',
                )
            )
        if service == "ad":
            result.append(
                MetricQuery(
                    "jvm_class_count",
                    "1",
                    'label_replace(sum by (service_namespace,job) (jvm_class_count{service_namespace="tracepilot",job="tracepilot/ad"}),"service_name","ad","job","tracepilot/ad")',
                )
            )
        if service == "astronomy-db":
            result.append(
                MetricQuery(
                    "postgresql_backends",
                    "1",
                    f"sum by (service_namespace,service_name) (postgresql_backends{{{selector}}})",
                )
            )
        if service == "valkey-cart":
            result.append(
                MetricQuery(
                    "valkey_clients",
                    "1",
                    f"sum by (service_namespace,service_name) (redis_clients_connected{{{selector}}})",
                )
            )
        return result

    async def query(self, spec: QuerySpec, context: RunContext) -> QueryResult:
        result = QueryResult("prometheus")
        step = max(1, ceil((spec.time_range.end - spec.time_range.start).total_seconds() / 299))
        for query in self.catalog(spec.service):
            result.metrics[query.name] = "EMPTY"
            start = spec.time_range.start + timedelta(seconds=query.rate_window_seconds)
            start += timedelta(microseconds=(-start.microsecond) % 1000)
            if start > spec.time_range.end:
                continue
            remaining = spec.limit - len(result.items)
            if remaining == 0:
                result.truncated = True
                break
            previous_rejected = result.rejected
            previous_items = len(result.items)
            try:
                payload = await self.http.get(
                    self.URL,
                    {
                        "query": query.expression,
                        "start": start.isoformat(),
                        "end": spec.time_range.end.isoformat(),
                        "step": step,
                        "limit": remaining,
                        "timeout": "5s",
                    },
                )
                rows = matrix_rows(payload, "matrix")
                result.truncated |= len(rows) >= remaining
                for row in rows[:remaining]:
                    try:
                        if not scoped_labels(row["metric"], spec):
                            raise ValueError("Metric scope rejected")
                        values = row["values"]
                        result.truncated |= len(values) > 300
                        points = [
                            Sample(observed_at=datetime.fromtimestamp(at, UTC), value=value)
                            for at, value in values[:300]
                        ]
                        if not points:
                            continue
                        nums = [point.value for point in points]
                        evidence_id, fingerprint = identity(
                            context.run_id,
                            "prometheus",
                            query.name,
                            spec.service,
                            spec.time_range.start.isoformat(),
                            spec.time_range.end.isoformat(),
                        )
                        result.items.append(
                            MetricEvidence(
                                evidence_id=evidence_id,
                                run_id=context.run_id,
                                fingerprint=fingerprint,
                                observed_at=points[-1].observed_at,
                                service_name=spec.service,
                                metric_name=query.name,
                                metric_unit=query.unit,
                                labels=MetricLabels(service_name=spec.service),
                                time_range=spec.time_range,
                                points=points,
                                summary=MetricSummary(
                                    sample_count=len(points),
                                    minimum=min(nums),
                                    maximum=max(nums),
                                    last=nums[-1],
                                ),
                            )
                        )
                    except (KeyError, TypeError, ValueError, OverflowError, OSError):
                        result.rejected += 1
            except BodyLimit:
                result.truncated = True
                result.metrics[query.name] = "UNAVAILABLE"
            except (httpx.HTTPError, TimeoutError):
                result.unavailable = True
                result.metrics[query.name] = "UNAVAILABLE"
            except (KeyError, TypeError, ValueError, AttributeError):
                result.rejected += 1
            if result.rejected > previous_rejected:
                result.metrics[query.name] = "REJECTED"
            elif len(result.items) > previous_items:
                result.metrics[query.name] = "OK"
        return result


class LokiAdapter:
    URL = "http://loki:3100/loki/api/v1/query_range"

    def __init__(self, http: FixedClient):
        self.http = http

    async def query(self, spec: QuerySpec, context: RunContext) -> QueryResult:
        result = QueryResult("loki")
        payload = await self.http.get(
            self.URL,
            {
                "query": f'{{service_namespace="tracepilot",service_name="{spec.service}"}}',
                "start": str(round(spec.time_range.start.timestamp() * 10**6) * 1000),
                "end": str(round(spec.time_range.end.timestamp() * 10**6) * 1000),
                "direction": "backward",
                "limit": spec.limit,
            },
        )
        used = 0
        severities = {"TRACE", "DEBUG", "INFO", "WARN", "ERROR", "FATAL"}
        for stream in matrix_rows(payload, "streams"):
            labels = stream["stream"]
            for line in stream["values"]:
                if used >= spec.limit:
                    result.truncated = True
                    return result
                used += 1
                try:
                    if not scoped_labels(labels, spec):
                        raise ValueError("Log scope rejected")
                    stamp = line[0]
                    observed = from_unix_ns(stamp)
                    if not spec.time_range.start <= observed <= spec.time_range.end:
                        raise ValueError("Log timestamp out of scope")
                    extra = line[2] if len(line) > 2 else {}
                    # Read only individual allowlisted metadata. The body at index 1 is never read.
                    raw_trace_id = extra.get("trace_id", labels.get("trace_id"))
                    raw_span_id = extra.get("span_id", labels.get("span_id"))
                    trace_id = known_id(raw_trace_id, TRACE_ID)
                    span_id = known_id(raw_span_id, SPAN_ID)
                    if (raw_trace_id and not trace_id) or (raw_span_id and not span_id):
                        raise ValueError("Malformed log trace or span identifier")
                    safe_attributes, detected = structured_log_fields(labels | extra)
                    severity = extra.get("severity_text", labels.get("severity_text"))
                    level = severity.upper() if isinstance(severity, str) else None
                    via_detection = level not in severities
                    if via_detection:
                        level = detected
                    number = extra.get("severity_number", labels.get("severity_number"))
                    if isinstance(number, str) and re.fullmatch(r"[0-9]{1,2}", number):
                        number = int(number)
                    number = number if type(number) is int and 1 <= number <= 24 else None
                    evidence_id, digest = identity(
                        context.run_id,
                        "loki",
                        spec.service,
                        str(stamp),
                        trace_id or "",
                        span_id or "",
                        level or "",
                        str(number),
                        str(safe_attributes.get("flags", "")),
                    )
                    result.items.append(
                        LogEvidence(
                            evidence_id=evidence_id,
                            run_id=context.run_id,
                            fingerprint=digest,
                            body_fingerprint=digest,
                            observed_at=observed,
                            service_name=spec.service,
                            trace_id=trace_id,
                            span_id=span_id,
                            severity_text=cast(Severity | None, level),
                            severity_source=("loki_detected" if via_detection else "otlp")
                            if level
                            else None,
                            severity_number=number,
                            safe_attributes=safe_attributes,
                        )
                    )
                except (IndexError, KeyError, TypeError, ValueError, OverflowError, AttributeError):
                    result.rejected += 1
        result.truncated |= used >= spec.limit
        return result


class TelemetryAdapters:
    def __init__(self, transport: httpx.AsyncBaseTransport | None = None):
        self.client = httpx.AsyncClient(
            transport=transport,
            follow_redirects=False,
            trust_env=False,
            headers={"Accept-Encoding": "identity", "Accept": "application/json"},
            limits=httpx.Limits(max_connections=7, max_keepalive_connections=7),
            timeout=TIMEOUT_SECONDS,
        )
        http = FixedClient(self.client)
        self.backends: dict[str, JaegerAdapter | PrometheusAdapter | LokiAdapter] = {
            "trace": JaegerAdapter(http),
            "metrics": PrometheusAdapter(http),
            "logs": LokiAdapter(http),
        }

    async def __aenter__(self):
        await self.client.__aenter__()
        return self

    async def __aexit__(self, *exc):
        await self.client.__aexit__(*exc)

    async def query(self, spec: QuerySpec, context: RunContext) -> QueryResult:
        limits = {
            "trace": context.query_budget.traces,
            "metrics": context.query_budget.metrics,
            "logs": context.query_budget.logs,
        }
        if (
            spec.service != context.target_service
            or spec.service not in OBSERVABLE_SERVICES
            or spec.project_scope != PROJECT_SCOPE
            or spec.time_range != context.time_range
            or not 1 <= spec.limit <= limits[spec.signal]
        ):
            raise ValueError("Invalid telemetry query scope or budget")
        sources: dict[str, Source] = {"trace": "jaeger", "metrics": "prometheus", "logs": "loki"}
        try:
            return await self.backends[spec.signal].query(spec, context)
        except BodyLimit:
            return QueryResult(sources[spec.signal], truncated=True)
        except (httpx.HTTPError, TimeoutError):
            return QueryResult(sources[spec.signal], unavailable=True)
        except (KeyError, TypeError, ValueError, AttributeError):
            return QueryResult(sources[spec.signal], rejected=1)
