from dataclasses import dataclass, field
from typing import Literal, Protocol

from tracepilot.core.errors import TelemetryUnavailable
from tracepilot.domain.evidence import EvidenceRecord
from tracepilot.domain.models import Contract, Evidence, RunContext, Signal, Source, TimeRange


class QuerySpec(Contract):
    signal: Signal
    project_scope: str
    service: str
    time_range: TimeRange
    limit: int


@dataclass
class QueryResult:
    source: Source
    items: list[EvidenceRecord] = field(default_factory=list)
    rejected: int = 0
    truncated: bool = False
    unavailable: bool = False
    metrics: dict[str, Literal["OK", "EMPTY", "UNAVAILABLE", "REJECTED"]] = field(
        default_factory=dict
    )


class TelemetryQueryPort(Protocol):
    async def query(self, spec: QuerySpec, context: RunContext) -> QueryResult | list[Evidence]: ...


class UnavailableTelemetryProvider:
    async def query(self, spec: QuerySpec, context: RunContext) -> list[Evidence]:
        raise TelemetryUnavailable
