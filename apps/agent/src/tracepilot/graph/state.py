from typing import TypedDict
from uuid import UUID

from tracepilot.application.rca import AnalysisResult, Challenge, Generation, PreparedAnalysis
from tracepilot.domain.evidence import EvidenceRecord
from tracepilot.domain.models import (
    Correlation,
    Evidence,
    EvidenceRef,
    Finding,
    RunContext,
    RunStatus,
    Source,
    SourceOutcome,
)
from tracepilot.infrastructure.telemetry.port import QuerySpec


class GraphState(TypedDict, total=False):
    run_id: UUID
    investigation_id: UUID
    request_context: RunContext
    investigation_plan: list[QuerySpec]
    evidence: list[EvidenceRecord | Evidence]
    source_results: dict[Source, SourceOutcome]
    evidence_refs: list[EvidenceRef]
    correlation_result: list[Correlation]
    findings: list[Finding]
    execution_status: RunStatus
    errors: list[str]
    prepared: PreparedAnalysis
    generation: Generation | None
    challenge: Challenge | None
    analysis: AnalysisResult
