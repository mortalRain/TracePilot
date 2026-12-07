from datetime import UTC, datetime
from hashlib import sha256
from typing import Annotated, Literal
from uuid import UUID, uuid5

from pydantic import (
    AwareDatetime,
    Field,
    FiniteFloat,
    TypeAdapter,
    field_validator,
    model_validator,
)

from tracepilot.domain.models import OBSERVABLE_SERVICES, Contract, TimeRange

TraceId = Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]
SpanId = Annotated[str, Field(pattern=r"^[0-9a-f]{16}$")]
Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
SpanKind = Literal["UNSPECIFIED", "INTERNAL", "SERVER", "CLIENT", "PRODUCER", "CONSUMER"]
SpanStatus = Literal["UNSET", "OK", "ERROR"]
Severity = Literal["TRACE", "DEBUG", "INFO", "WARN", "ERROR", "FATAL"]
Operation = Literal[
    "CheckoutService/PlaceOrder", "HTTP GET", "HTTP POST", "HTTP PUT", "HTTP DELETE", "other"
]
MetricName = Literal[
    "request_rate",
    "error_rate",
    "p95_latency",
    "app_count",
    "checkout_rpc_count",
    "jvm_class_count",
    "postgresql_backends",
    "valkey_clients",
]


class RecordedEvidence(Contract):
    evidence_id: UUID
    run_id: UUID
    observed_at: AwareDatetime
    service_name: str
    project_scope: Literal["tracepilot"] = "tracepilot"
    fingerprint: Digest
    redaction_status: Literal["SAFE_FIELDS_ONLY"] = "SAFE_FIELDS_ONLY"

    @field_validator("service_name")
    @classmethod
    def known_service(cls, service: str) -> str:
        if service not in OBSERVABLE_SERVICES:
            raise ValueError("Unrecognized evidence service")
        return service


class TraceEvidence(RecordedEvidence):
    source: Literal["jaeger"] = "jaeger"
    evidence_type: Literal["trace"] = "trace"
    trace_id: TraceId
    span_id: SpanId
    parent_span_id: SpanId | None = None
    operation_name: Operation
    span_kind: SpanKind
    status_code: SpanStatus
    duration_ms: FiniteFloat = Field(ge=0)
    http_status: int | None = Field(default=None, ge=100, le=599)


class Sample(Contract):
    observed_at: AwareDatetime
    value: FiniteFloat


class MetricLabels(Contract):
    service_namespace: Literal["tracepilot"] = "tracepilot"
    service_name: str


class MetricSummary(Contract):
    sample_count: int = Field(ge=1, le=300)
    minimum: FiniteFloat
    maximum: FiniteFloat
    last: FiniteFloat


class MetricEvidence(RecordedEvidence):
    source: Literal["prometheus"] = "prometheus"
    evidence_type: Literal["metrics"] = "metrics"
    metric_name: MetricName
    metric_unit: Literal["1/s", "s", "1"]
    labels: MetricLabels
    time_range: TimeRange
    points: list[Sample] = Field(min_length=1, max_length=300)
    summary: MetricSummary

    @model_validator(mode="after")
    def valid_observations(self):
        times = [point.observed_at for point in self.points]
        if (
            times != sorted(set(times))
            or not self.time_range.start <= times[0] <= times[-1] <= self.time_range.end
        ):
            raise ValueError("Invalid metric sample times")
        if self.labels.service_name != self.service_name or self.observed_at != times[-1]:
            raise ValueError("Inconsistent metric identity")
        return self


class LogEvidence(RecordedEvidence):
    source: Literal["loki"] = "loki"
    evidence_type: Literal["logs"] = "logs"
    trace_id: TraceId | None = None
    span_id: SpanId | None = None
    severity_text: Severity | None = None
    severity_source: Literal["otlp", "loki_detected"] | None = None
    severity_number: int | None = Field(default=None, ge=1, le=24)
    body_fingerprint: Digest
    safe_attributes: dict[Literal["flags"], Annotated[int, Field(ge=0, le=255)]] = Field(
        default_factory=dict
    )


EvidenceRecord = Annotated[
    TraceEvidence | MetricEvidence | LogEvidence, Field(discriminator="evidence_type")
]
EVIDENCE = TypeAdapter[EvidenceRecord](EvidenceRecord)


def identity(run_id: UUID, source: str, *safe_fields: str) -> tuple[UUID, str]:
    fingerprint = sha256("\0".join((source, *safe_fields)).encode()).hexdigest()
    return uuid5(run_id, fingerprint), fingerprint


def from_unix_ns(value: object) -> datetime:
    if not isinstance(value, str | int) or isinstance(value, bool):
        raise ValueError("Invalid Unix timestamp")
    seconds, nanos = divmod(int(value), 10**9)
    return datetime.fromtimestamp(seconds, UTC).replace(microsecond=nanos // 1000)
