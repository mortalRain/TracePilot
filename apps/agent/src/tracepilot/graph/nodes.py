import asyncio
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID

from tracepilot.application.query_policy import plan_for
from tracepilot.core.errors import TelemetryUnavailable
from tracepilot.domain.evidence import (
    EVIDENCE,
    EvidenceRecord,
    LogEvidence,
    MetricEvidence,
    TraceEvidence,
)
from tracepilot.domain.models import (
    OBSERVABLE_SERVICES,
    PROJECT_SCOPE,
    SERVICES,
    Correlation,
    DiagnosticReport,
    Evidence,
    EvidenceRef,
    RunStatus,
    Signal,
    Source,
    SourceOutcome,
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
    evidence: list[EvidenceRecord | Evidence] = []
    source_by_signal: dict[Signal, Source] = {
        "trace": "jaeger",
        "metrics": "prometheus",
        "logs": "loki",
    }
    codes: list[str] = []
    outcomes: dict[Source, SourceOutcome] = {}

    async def query(spec: QuerySpec):
        try:
            return await provider.query(spec, state["request_context"])
        except TelemetryUnavailable:
            return None

    specs = state["investigation_plan"]
    results = await asyncio.gather(*(query(spec) for spec in specs))
    for spec, result in zip(specs, results, strict=True):
        expected = source_by_signal[spec.signal]
        if result is None:
            outcomes[expected] = SourceOutcome(status="UNAVAILABLE")
            if "TELEMETRY_ADAPTER_UNAVAILABLE" not in codes:
                codes.append("TELEMETRY_ADAPTER_UNAVAILABLE")
            continue
        if isinstance(result, list):
            if any(item.source != "fixture" for item in result):
                raise ValueError("Untyped production evidence")
            evidence.extend(check_evidence(spec, state["run_id"], result))
            outcomes["fixture"] = SourceOutcome(status="OK" if evidence else "EMPTY")
            continue

        rejected = result.rejected
        accepted = 0
        maximum = 500 if spec.signal == "trace" else spec.limit
        truncated = result.truncated or len(result.items) > maximum
        for item in result.items[:maximum]:
            safe = EVIDENCE.validate_python(item.model_dump())
            if (
                safe.source != expected
                or result.source != expected
                or safe.run_id != state["run_id"]
                or safe.service_name not in OBSERVABLE_SERVICES
                or (spec.signal != "trace" and safe.service_name != spec.service)
                or not spec.time_range.start <= safe.observed_at <= spec.time_range.end
            ):
                rejected += 1
                continue
            evidence.append(safe)
            accepted += 1
        status: Literal["OK", "EMPTY", "UNAVAILABLE", "REJECTED"]
        if result.unavailable:
            status = "UNAVAILABLE"
        elif rejected:
            status = "REJECTED"
        elif truncated and not accepted:
            status = "UNAVAILABLE"
        else:
            status = "OK" if accepted else "EMPTY"
        outcomes[expected] = SourceOutcome(
            status=status, rejected=rejected, truncated=truncated, metrics=result.metrics
        )
        if status in {"UNAVAILABLE", "REJECTED"}:
            codes.append(f"{expected.upper()}_TELEMETRY_{status}")
    return {"evidence": evidence, "source_results": outcomes, "errors": codes}


def normalize_evidence(state: GraphState) -> GraphState:
    keyed: dict[tuple[Source, str], EvidenceRecord | Evidence] = {}
    fixture_ids: set[UUID] = set()
    for item in state["evidence"]:
        if isinstance(item, Evidence):
            if item.evidence_id in fixture_ids:
                raise ValueError("Duplicate evidence identifier")
            fixture_ids.add(item.evidence_id)
            keyed[(item.source, str(item.evidence_id))] = item
        else:
            keyed.setdefault((item.source, item.fingerprint), item)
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
    traces: dict[str, list[tuple[UUID, Signal]]] = defaultdict(list)
    samples: dict[str, list[tuple[datetime, UUID, Signal]]] = defaultdict(list)
    for item in state["evidence"]:
        if isinstance(item, MetricEvidence):
            samples[item.service_name].extend(
                (point.observed_at, item.evidence_id, "metrics") for point in item.points
            )
        else:
            samples[item.service_name].append(
                (item.observed_at, item.evidence_id, item.evidence_type)
            )
        if (
            isinstance(item, TraceEvidence | LogEvidence | Evidence)
            and item.trace_id
            and item.evidence_type != "metrics"
        ):
            traces[item.trace_id].append((item.evidence_id, item.evidence_type))
    evidence_groups = [
        Correlation(basis="trace_id", evidence_ids=[identity for identity, _ in group])
        for group in traces.values()
        if {"trace", "logs"} <= {signal for _, signal in group}
    ]
    seen: set[tuple[UUID, ...]] = set()
    window = timedelta(seconds=60)
    for timeline in samples.values():
        timeline.sort()
        times = [at for at, _, _ in timeline]
        anchors = {at for at, _, signal in timeline if signal != "metrics"}
        for anchor in sorted(anchors):
            for start, end in ((anchor - window, anchor), (anchor, anchor + window)):
                begin, stop = bisect_left(times, start), bisect_right(times, end)
                group = {identity: signal for _, identity, signal in timeline[begin:stop]}
                if len(set(group.values())) < 2:
                    continue
                key = tuple(sorted(group))
                if key not in seen:
                    seen.add(key)
                    evidence_groups.append(
                        Correlation(basis="service_time", evidence_ids=list(key))
                    )
    return {"correlation_result": evidence_groups}


def build_evidence_summary(state: GraphState) -> GraphState:
    status = RunStatus.BLOCKED if state["errors"] else RunStatus.SUCCEEDED
    return {"execution_status": status, "findings": []}


def build_diagnostic_report(state: GraphState) -> GraphState:
    return {"findings": state["analysis"].findings}


def result_for(state: GraphState) -> DiagnosticReport:
    status: Literal[RunStatus.SUCCEEDED, RunStatus.BLOCKED]
    status = (
        RunStatus.BLOCKED if state["execution_status"] == RunStatus.BLOCKED else RunStatus.SUCCEEDED
    )
    analysis = state.get("analysis")
    return DiagnosticReport(
        context=state["request_context"],
        execution_status=status,
        evidence_refs=state["evidence_refs"],
        evidence_counts=dict(Counter(e.source for e in state["evidence"])),
        source_results=state.get("source_results", {}),
        correlations=state["correlation_result"],
        findings=state["findings"],
        hypotheses=analysis.hypotheses if analysis else [],
        errors=state["errors"],
        analysis_status=analysis.status if analysis else "ANALYSIS_NOT_IMPLEMENTED",
        analysis_summary=analysis.summary if analysis else None,
        analysis_metadata=analysis.metadata if analysis else None,
        recommended_checks=analysis.checks if analysis else [],
        evidence_completeness=analysis.completeness if analysis else None,
    )
