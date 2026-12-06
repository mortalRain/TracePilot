from typing import Protocol

from tracepilot.core.errors import TelemetryUnavailable
from tracepilot.domain.models import Contract, Evidence, RunContext, Signal, TimeRange


class QuerySpec(Contract):
    signal: Signal
    project_scope: str
    service: str
    time_range: TimeRange
    limit: int


class TelemetryQueryPort(Protocol):
    async def query(self, spec: QuerySpec, context: RunContext) -> list[Evidence]: ...


class UnavailableTelemetryProvider:
    async def query(self, spec: QuerySpec, context: RunContext) -> list[Evidence]:
        raise TelemetryUnavailable
