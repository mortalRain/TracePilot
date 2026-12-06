from collections import Counter, defaultdict
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID

from tracepilot.application.query_policy import plan_for
from tracepilot.core.errors import TelemetryUnavailable
from tracepilot.domain.models import (
    PROJECT_SCOPE,
    SERVICES,
    Correlation,
    DiagnosticReport,
    Evidence,
    EvidenceRef,
    RunStatus,
)
from tracepilot.graph.state import GraphState
from tracepilot.infrastructure.telemetry.port import QuerySpec, TelemetryQueryPort


def validate_scope(state: GraphState) -> GraphState:
    ctx = state["request_context"]
    if ctx.project_scope != PROJECT_SCOPE or ctx.target_service not in SERVICES:
        raise ValueError("Invalid scope")
    if ctx.run_id != state["run_id"] or ctx.investigation_id != state["investigation_id"]:
        raise ValueError("Invalid run identity")
    return {"execution_status": RunStatus.RUNNING}


def plan_investigation(state: GraphState) -> GraphState:
    return {"investigation_plan": plan_for(state["request_context"])}


def check_evidence(spec: QuerySpec, run_id: UUID, items: list[Evidence]) -> list[Evidence]:
    if len(items) > spec.limit:
        raise ValueError("Provider exceeded query budget")
    evidence = [Evidence.model_validate(item.model_dump()) for item in items]
    if any(
        item.run_id != run_id
        or item.service_name != spec.service
        or item.evidence_type != spec.signal
        or not spec.time_range.start <= item.observed_at <= spec.time_range.end
        for item in evidence
    ):
        raise ValueError("Evidence outside query contract")
    return evidence


async def collect_evidence(state: GraphState, provider: TelemetryQueryPort) -> GraphState:
    evidence: list[Evidence] = []
    try:
        for spec in state["investigation_plan"]:
            result = await provider.query(spec, state["request_context"])
            evidence.extend(check_evidence(spec, state["run_id"], result))
    except TelemetryUnavailable:
        return {
            "evidence": [],
            "execution_status": RunStatus.BLOCKED,
            "errors": ["TELEMETRY_ADAPTER_UNAVAILABLE"],
        }
    return {"evidence": evidence}


def normalize_evidence(state: GraphState) -> GraphState:
    keyed = {item.evidence_id: item for item in state["evidence"]}
    if len(keyed) != len(state["evidence"]):
        raise ValueError("Duplicate evidence identifier")
    canonical = sorted(keyed.values(), key=lambda item: (item.observed_at, str(item.evidence_id)))
    return {
        "evidence": canonical,
        "evidence_refs": [
            EvidenceRef(
                evidence_id=item.evidence_id, source=item.source, reference_id=item.fingerprint
            )
            for item in canonical
        ],
    }


def correlate_evidence(state: GraphState) -> GraphState:
    traces: dict[str, list[UUID]] = defaultdict(list)
    for item in state["evidence"]:
        if item.trace_id:
            traces[item.trace_id].append(item.evidence_id)
    evidence_groups: list[Correlation] = [
        Correlation(basis="trace_id", evidence_ids=group)
        for group in traces.values()
        if len(group) > 1
    ]
    windows: dict[str, tuple[datetime, list[UUID]]] = {}
    for item in state["evidence"]:
        anchor, group = windows.get(item.service_name, (item.observed_at, []))
        if item.observed_at - anchor > timedelta(minutes=1):
            if len(group) > 1:
                evidence_groups.append(Correlation(basis="service_time", evidence_ids=group))
            anchor, group = item.observed_at, []
        group.append(item.evidence_id)
        windows[item.service_name] = (anchor, group)
    evidence_groups.extend(
        Correlation(basis="service_time", evidence_ids=group)
        for _, group in windows.values()
        if len(group) > 1
    )
    return {"correlation_result": evidence_groups}


def build_evidence_summary(state: GraphState) -> GraphState:
    status = RunStatus.BLOCKED if state["errors"] else RunStatus.SUCCEEDED
    return {"execution_status": status, "findings": []}


def result_for(state: GraphState) -> DiagnosticReport:
    status: Literal[RunStatus.SUCCEEDED, RunStatus.BLOCKED]
    status = (
        RunStatus.BLOCKED if state["execution_status"] == RunStatus.BLOCKED else RunStatus.SUCCEEDED
    )
    return DiagnosticReport(
        context=state["request_context"],
        execution_status=status,
        evidence_refs=state["evidence_refs"],
        evidence_counts=dict(Counter(e.source for e in state["evidence"])),
        correlations=state["correlation_result"],
        findings=state["findings"],
        hypotheses=[],
        errors=state["errors"],
    )
