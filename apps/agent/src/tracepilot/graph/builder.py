from collections.abc import Awaitable, Callable
from typing import Literal

from langgraph.graph import END, START, StateGraph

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


async def run_graph(
    context: RunContext,
    provider: TelemetryQueryPort,
    event: Callable[[Phase, str], Awaitable[None]],
    publish: Callable[[DiagnosticReport, list[EvidenceRecord]], Awaitable[None]],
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
    graph.add_node("persist_result", persist)
    for source, target in zip((START, *NODES), (*NODES, END), strict=True):
        graph.add_edge(source, target)
    await graph.compile().ainvoke(
        {
            "run_id": context.run_id,
            "investigation_id": context.investigation_id,
            "request_context": context,
            "errors": [],
        }
    )
