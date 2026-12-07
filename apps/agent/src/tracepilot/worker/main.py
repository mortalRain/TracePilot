import asyncio
import logging
import os
import signal
import sys
import time

from tracepilot.application.deepseek import DeepSeekClient
from tracepilot.core.config import WorkerSettings, database_url
from tracepilot.infrastructure.database.connection import create_pool, sessions
from tracepilot.infrastructure.queue.store import RunStore
from tracepilot.infrastructure.telemetry.adapters import TelemetryAdapters
from tracepilot.worker.processor import process_claim

LOG = logging.getLogger(__name__)


def health(settings: WorkerSettings) -> int:
    try:
        healthy = time.time() - settings.heartbeat_path.stat().st_mtime < (
            3 * settings.heartbeat_seconds
        )
    except OSError:
        healthy = False
    return 0 if healthy else 1


async def serve(settings: WorkerSettings) -> None:
    if settings.concurrency != 1:
        raise ValueError("This Worker supports one leased run at a time")
    settings.heartbeat_path.parent.mkdir(parents=True, exist_ok=True)
    engine = create_pool(database_url())
    store = RunStore(sessions(engine), settings)
    stopping = asyncio.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        asyncio.get_running_loop().add_signal_handler(sig, stopping.set)
    try:
        async with (
            TelemetryAdapters() as provider,
            DeepSeekClient(os.environ.get("DEEPSEEK_API_KEY", "")) as model,
        ):
            while not stopping.is_set():
                try:
                    claim = await store.claim()
                    settings.heartbeat_path.touch()
                    if claim is not None:
                        await process_claim(store, claim, provider, touch_health=True, model=model)
                        continue
                except Exception:
                    LOG.error("worker_iteration_failed")
                try:
                    await asyncio.wait_for(stopping.wait(), timeout=settings.poll_seconds)
                except TimeoutError:
                    pass
    finally:
        await engine.dispose()


def main() -> int:
    settings = WorkerSettings()
    if sys.argv[1:] == ["health"]:
        return health(settings)
    if sys.argv[1:]:
        return 2
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    asyncio.run(serve(settings))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
