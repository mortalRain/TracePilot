from datetime import UTC, datetime, timedelta
from enum import StrEnum
from math import isfinite
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator

PROJECT_SCOPE: Literal["tracepilot"] = "tracepilot"
GRAPH_VERSION = "wp01b6-v1"
OBSERVABLE_SERVICES = frozenset(
    {
        "ad",
        "astronomy-db",
        "cart",
        "checkout",
        "currency",
        "email",
        "flagd",
        "frontend",
        "frontend-proxy",
        "image-provider",
        "payment",
        "product-catalog",
        "quote",
        "recommendation",
        "shipping",
        "valkey-cart",
    }
)
TELEMETRY_INFRASTRUCTURE = frozenset({"jaeger", "loki", "otel-collector", "prometheus", "grafana"})
SERVICES = OBSERVABLE_SERVICES - {"flagd", "frontend-proxy", "image-provider"}
RealSource = Literal["jaeger", "prometheus", "loki"]
Source = Literal["jaeger", "prometheus", "loki", "fixture"]
Signal = Literal["trace", "metrics", "logs"]
ShortText = Annotated[str, Field(min_length=1, max_length=2000)]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)


class RunStatus(StrEnum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    BLOCKED = "BLOCKED"


def can_transition(old: RunStatus, new: RunStatus) -> bool:
    return (old == RunStatus.QUEUED and new == RunStatus.RUNNING) or (
        old == RunStatus.RUNNING
        and new in {RunStatus.QUEUED, RunStatus.SUCCEEDED, RunStatus.FAILED, RunStatus.BLOCKED}
    )


class TimeRange(Contract):
    start: AwareDatetime
    end: AwareDatetime

    @field_validator("start", "end", mode="before")
    @classmethod
    def explicit_timezone_input(cls, value: object) -> object:
        if isinstance(value, str):
            return datetime.fromisoformat(value)
        if isinstance(value, datetime):
            return value
        raise ValueError("Expected a timezone-aware datetime")

    @field_validator("start", "end")
    @classmethod
    def to_utc(cls, value: datetime) -> datetime:
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def valid_window(self) -> Self:
        if not timedelta(0) < self.end - self.start <= timedelta(hours=6):
            raise ValueError("Time window must be positive and at most six hours")
        return self


def default_window() -> TimeRange:
    now = datetime.now(UTC)
    return TimeRange(start=now - timedelta(minutes=30), end=now)


class QueryBudget(Contract):
    traces: int = Field(default=50, ge=1, le=50, strict=True)
    logs: int = Field(default=200, ge=1, le=200, strict=True)
    metrics: int = Field(default=100, ge=1, le=100, strict=True)


class InvestigationInput(Contract):
    target_service: str
    symptom_summary: ShortText
    time_range: TimeRange = Field(default_factory=default_window)

    @field_validator("symptom_summary")
    @classmethod
    def valid_text(cls, value: str) -> str:
        if "\x00" in value or not value.strip():
            raise ValueError("Invalid symptom summary")
        try:
            value.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise ValueError("Invalid symptom summary encoding") from exc
        return value

    @field_validator("target_service")
    @classmethod
    def known_service(cls, value: str) -> str:
        if value not in OBSERVABLE_SERVICES | TELEMETRY_INFRASTRUCTURE:
            raise ValueError("Unknown TracePilot service")
        return value


class InvestigationCreate(InvestigationInput):
    @field_validator("target_service")
    @classmethod
    def investigatable(cls, value: str) -> str:
        if value not in SERVICES:
            raise ValueError("Service is not an investigation target")
        return value


class Investigation(InvestigationInput):
    investigation_id: UUID
    project_scope: Literal["tracepilot"]
    status: Literal["OPEN"] | RunStatus
    created_at: AwareDatetime
    updated_at: AwareDatetime


class RunInput(Contract):
    query_budget: QueryBudget = Field(default_factory=QueryBudget)


class RunContext(Contract):
    run_id: UUID
    investigation_id: UUID
    project_scope: Literal["tracepilot"]
    target_service: str
    time_range: TimeRange
    query_budget: QueryBudget
    correlation_id: UUID
    graph_version: str


class Evidence(Contract):
    evidence_id: UUID
    run_id: UUID
    source: Source
    evidence_type: Signal
    observed_at: AwareDatetime
    service_name: str
    trace_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    span_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{16}$")
    fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    safe_attributes: dict[str, int | float]
    redaction_status: Literal["SAFE_FIELDS_ONLY"] = "SAFE_FIELDS_ONLY"

    @field_validator("safe_attributes")
    @classmethod
    def allowlisted_values(cls, value: dict[str, int | float]) -> dict[str, int | float]:
        if not set(value) <= {"duration_ms", "http_status", "sample_count"}:
            raise ValueError("Unsupported evidence attributes")
        if not all(isfinite(number) and number >= 0 for number in value.values()):
            raise ValueError("Unsafe numeric attribute")
        return value


class EvidenceRef(Contract):
    evidence_id: UUID
    source: Source
    reference_id: str = Field(min_length=1, max_length=80, pattern=r"^[a-zA-Z0-9_.:-]+$")


class Hypothesis(Contract):
    hypothesis_id: UUID
    run_id: UUID
    statement: ShortText
    rank: int = Field(default=1, ge=1, le=3)
    mechanism: ShortText | None = None
    confidence: float | None = Field(default=None, ge=0, le=1)
    missing_evidence: list[ShortText] = Field(default_factory=list, max_length=6)
    status: Literal["candidate", "supported", "rejected", "inconclusive"]
    supporting_evidence: list[EvidenceRef]
    contradicting_evidence: list[EvidenceRef]


class Finding(Contract):
    finding_id: UUID
    run_id: UUID
    category: Literal["observation", "root_cause"]
    severity: Literal["info", "low", "medium", "high", "critical"]
    confidence: float = Field(ge=0, le=1)
    summary: ShortText
    mechanism: ShortText | None = None
    affected_services: list[str] = Field(default_factory=list)
    supporting_evidence_ids: list[UUID]
    contradicting_evidence_ids: list[UUID]

    @model_validator(mode="after")
    def require_root_cause_evidence(self) -> Self:
        if self.category == "root_cause" and not self.supporting_evidence_ids:
            raise ValueError("Root cause requires supporting evidence")
        return self


class Correlation(Contract):
    basis: Literal["trace_id", "service_time"]
    evidence_ids: list[UUID]


class SourceOutcome(Contract):
    status: Literal["OK", "EMPTY", "UNAVAILABLE", "REJECTED"]
    rejected: int = Field(default=0, ge=0)
    truncated: bool = False
    metrics: dict[str, Literal["OK", "EMPTY", "UNAVAILABLE", "REJECTED"]] = Field(
        default_factory=dict
    )


AnalysisStatus = Literal[
    "ANALYSIS_NOT_IMPLEMENTED",
    "COMPLETED",
    "PARTIAL_EVIDENCE",
    "INSUFFICIENT_EVIDENCE",
    "MODEL_UNAVAILABLE",
    "OUTPUT_REJECTED",
]
RecommendedCheck = Literal[
    "compare_baseline",
    "inspect_upstream",
    "inspect_downstream",
    "verify_error_signals",
    "collect_more_evidence",
]


class EvidenceCompleteness(Contract):
    provider_results: dict[Source, SourceOutcome]
    evidence_counts: dict[Source, int]
    signal_types: list[Signal]
    time_range: TimeRange
    correlation_count: int = Field(ge=0)
    context_record_count: int = Field(ge=0)
    context_truncated: bool
    complete: bool


class AnalysisMetadata(Contract):
    model_id: Literal["deepseek-flash"] = "deepseek-flash"
    model_version: Literal["DeepSeek-V4.1-Flash-1017"] = "DeepSeek-V4.1-Flash-1017"
    prompt_version: Literal["wp01b6-v1"] = "wp01b6-v1"
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    latency_ms: int = Field(default=0, ge=0)
    request_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_.:-]{1,100}$")
    attempt_count: int = Field(default=0, ge=0, le=2)
    usage_complete: bool = True
    completed_phases: list[Literal["generation", "challenge"]] = Field(
        default_factory=list, max_length=2
    )
    failure_code: str | None = Field(default=None, pattern=r"^[A-Z0-9_]{1,48}$")
    confidence_kind: Literal["UNCALIBRATED_MODEL_SELF_ASSESSMENT"] = (
        "UNCALIBRATED_MODEL_SELF_ASSESSMENT"
    )


class DiagnosticReport(Contract):
    context: RunContext
    execution_status: Literal[RunStatus.SUCCEEDED, RunStatus.BLOCKED]
    evidence_refs: list[EvidenceRef]
    evidence_counts: dict[Source, int]
    source_results: dict[Source, SourceOutcome] = Field(default_factory=dict)
    correlations: list[Correlation]
    findings: list[Finding]
    hypotheses: list[Hypothesis]
    errors: list[str]
    analysis_status: AnalysisStatus = "ANALYSIS_NOT_IMPLEMENTED"
    analysis_summary: ShortText | None = None
    analysis_metadata: AnalysisMetadata | None = None
    recommended_checks: list[RecommendedCheck] = Field(default_factory=list)
    evidence_completeness: EvidenceCompleteness | None = None


class RunView(Contract):
    run_id: UUID
    investigation_id: UUID
    status: RunStatus
    attempt_count: int
    created_at: AwareDatetime
    started_at: AwareDatetime | None
    finished_at: AwareDatetime | None
    graph_version: str
    correlation_id: UUID
    result_json: DiagnosticReport | None
    error_code: str | None


class EventView(Contract):
    seq: int
    event_type: str
    created_at: AwareDatetime
    payload: dict[str, str | int]
