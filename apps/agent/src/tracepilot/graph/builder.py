from collections.abc import Awaitable, Callable
from typing import Literal

from langgraph.graph import END, START, StateGraph

from tracepilot.application.rca import Analyzer, prepare
from tracepilot.domain.evidence import EvidenceRecord, RecordedEvidence
from tracepilot.domain.models import DiagnosticReport, RunContext
from tracepilot.graph import nodes
from tracepilot.graph.state import GraphState
from tracepilot.infrastructure.telemetry.port import TelemetryQueryPort

Phase = Literal["GRAPH_NODE_STARTED", "GRAPH_NODE_COMPLETED"]
NODES = (
    "validate_scope",
    "plan_investigation",
    "collect_evidence",
    "normalize_evidence",
    "correlate_evidence",
    "build_evidence_summary",
    "persist_result",
)


ANALYSIS_NODES = (
    "prepare_analysis_context",
    "generate_hypotheses",
    "challenge_hypotheses",
    "validate_analysis",
    "build_diagnostic_report",
)


async def run_graph(
    context: RunContext,
    provider: TelemetryQueryPort,
    event: Callable[[Phase, str], Awaitable[None]],
    publish: Callable[[DiagnosticReport, list[EvidenceRecord]], Awaitable[None]],
    analyzer: Analyzer | None = None,
) -> None:
    graph: StateGraph[GraphState, None, GraphState, GraphState] = StateGraph(GraphState)

    async def collect(state: GraphState) -> GraphState:
        return await nodes.collect_evidence(state, provider)

    async def persist(state: GraphState) -> GraphState:
        await event("GRAPH_NODE_STARTED", "persist_result")
        await publish(
            nodes.result_for(state),
            [item for item in state["evidence"] if isinstance(item, RecordedEvidence)],
        )
        return {}

    def instrument(name: str, function: Callable[[GraphState], GraphState]):
        async def node(state: GraphState) -> GraphState:
            await event("GRAPH_NODE_STARTED", name)
            changes = function(state)
            await event("GRAPH_NODE_COMPLETED", name)
            return changes

        return node

    async def observed_collect(state: GraphState) -> GraphState:
        await event("GRAPH_NODE_STARTED", "collect_evidence")
        changes = await collect(state)
        await event("GRAPH_NODE_COMPLETED", "collect_evidence")
        return changes

    graph.add_node("validate_scope", instrument("validate_scope", nodes.validate_scope))
    graph.add_node("plan_investigation", instrument("plan_investigation", nodes.plan_investigation))
    graph.add_node("collect_evidence", observed_collect)
    graph.add_node("normalize_evidence", instrument("normalize_evidence", nodes.normalize_evidence))
    graph.add_node("correlate_evidence", instrument("correlate_evidence", nodes.correlate_evidence))
    graph.add_node(
        "build_evidence_summary", instrument("build_evidence_summary", nodes.build_evidence_summary)
    )
    selected: tuple[str, ...] = NODES
    if analyzer is not None:

        def prepare_context(state: GraphState) -> GraphState:
            return {
                "prepared": prepare(
                    state["request_context"],
                    analyst.symptom,
                    (item for item in state["evidence"] if isinstance(item, RecordedEvidence)),
                    state["source_results"],
                    state["correlation_result"],
                )
            }

        async def generate(state: GraphState) -> GraphState:
            await event("GRAPH_NODE_STARTED", "generate_hypotheses")
            value = await analyst.generate(state["prepared"])
            await event("GRAPH_NODE_COMPLETED", "generate_hypotheses")
            return {"generation": value}

        async def challenge(state: GraphState) -> GraphState:
            await event("GRAPH_NODE_STARTED", "challenge_hypotheses")
            value = await analyst.challenge(state["prepared"], state.get("generation"))
            await event("GRAPH_NODE_COMPLETED", "challenge_hypotheses")
            return {"challenge": value}

        def validate(state: GraphState) -> GraphState:
            return {
                "analysis": analyst.finish(
                    state["prepared"], state.get("generation"), state.get("challenge")
                )
            }

        analyst = analyzer
        graph.add_node(
            "prepare_analysis_context", instrument("prepare_analysis_context", prepare_context)
        )
        graph.add_node("generate_hypotheses", generate)
        graph.add_node("challenge_hypotheses", challenge)
        graph.add_node("validate_analysis", instrument("validate_analysis", validate))
        graph.add_node(
            "build_diagnostic_report",
            instrument("build_diagnostic_report", nodes.build_diagnostic_report),
        )
        selected = (*NODES[:-1], *ANALYSIS_NODES, "persist_result")
    graph.add_node("persist_result", persist)
    for source, target in zip((START, *selected), (*selected, END), strict=True):
        graph.add_edge(source, target)
    await graph.compile().ainvoke(
        {
            "run_id": context.run_id,
            "investigation_id": context.investigation_id,
            "request_context": context,
            "errors": [],
        }
    )
