import asyncio
import logging

from tracepilot.application.deepseek import DeepSeekClient
from tracepilot.application.rca import Analyzer
from tracepilot.core.errors import LeaseLost
from tracepilot.domain.evidence import EvidenceRecord
from tracepilot.domain.models import DiagnosticReport
from tracepilot.graph.builder import Phase, run_graph
from tracepilot.infrastructure.queue.store import Claim, RunStore
from tracepilot.infrastructure.telemetry.port import TelemetryQueryPort

LOG = logging.getLogger(__name__)


async def process_claim(
    store: RunStore,
    claim: Claim,
    provider: TelemetryQueryPort,
    *,
    touch_health: bool = False,
    model: DeepSeekClient | None = None,
) -> None:
    async def heartbeat() -> None:
        while True:
            await asyncio.sleep(store.settings.heartbeat_seconds)
            await store.heartbeat(claim)
            if touch_health:
                store.settings.heartbeat_path.touch()

    async def event(phase: Phase, node: str) -> None:
        await store.record(claim, phase, node)

    async def publish(report: DiagnosticReport, evidence: list[EvidenceRecord]) -> None:
        await store.finish(claim, report, evidence)

    async def reserve() -> int | None:
        return await store.reserve_model_call(claim)

    analyzer = (
        Analyzer(model, reserve, claim.symptom_summary, claim.model_call_count)
        if model is not None
        else None
    )
    await store.record(claim, "RUN_STARTED")
    pulse = asyncio.create_task(heartbeat())
    graph = asyncio.create_task(run_graph(claim.context, provider, event, publish, analyzer))
    try:
        done, _ = await asyncio.wait((graph, pulse), return_when=asyncio.FIRST_COMPLETED)
        if graph in done:
            await graph
        else:
            await pulse
    except LeaseLost:
        LOG.warning("lease_lost run_id=%s", claim.context.run_id)
    except Exception:
        graph.cancel()
        await asyncio.gather(graph, return_exceptions=True)
        LOG.warning("run_execution_failed run_id=%s", claim.context.run_id)
        try:
            await store.fail(claim)
        except LeaseLost:
            LOG.warning("lease_lost run_id=%s", claim.context.run_id)
    finally:
        for task in (pulse, graph):
            if not task.done():
                task.cancel()
        await asyncio.gather(pulse, graph, return_exceptions=True)
