import os
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import URL


@dataclass(frozen=True)
class WorkerSettings:
    concurrency: int = 1
    lease_seconds: int = 60
    heartbeat_seconds: int = 15
    max_attempts: int = 3
    poll_seconds: float = 1
    heartbeat_path: Path = Path("/tmp/tracepilot-worker/heartbeat")


def database_url() -> URL:
    return URL.create(
        "postgresql+asyncpg",
        username="postgres",
        password=os.environ["TRACEPILOT_AGENT_DB_PASSWORD"],
        host="agent-db",
        port=5432,
        database="tracepilot",
    )
