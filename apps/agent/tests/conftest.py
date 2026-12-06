from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.schema import CreateSchema, DropSchema

from tracepilot.core.config import WorkerSettings, database_url
from tracepilot.infrastructure.database.connection import create_pool, sessions
from tracepilot.infrastructure.queue.store import RunStore

ROOT = Path(__file__).resolve().parents[1]


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    report = outcome.get_result()
    if report.when == "call":
        item.wp01b4_passed = report.passed


@pytest.fixture
async def postgres_store(request):
    schema = f"wp01b4_test_{uuid4().hex}"
    url = database_url()
    admin = create_pool(url)
    async with admin.begin() as connection:
        await connection.execute(CreateSchema(schema))
    await admin.dispose()
    engine = create_async_engine(
        url, connect_args={"server_settings": {"search_path": schema}}, hide_parameters=True
    )
    try:
        async with engine.begin() as connection:

            def upgrade(sync_connection):
                config = Config(ROOT / "alembic.ini")
                config.attributes["connection"] = sync_connection
                command.upgrade(config, "head")

            await connection.run_sync(upgrade)
        yield RunStore(sessions(engine), WorkerSettings())
    finally:
        await engine.dispose()
        if getattr(request.node, "wp01b4_passed", False):
            cleanup = create_pool(url)
            try:
                async with cleanup.begin() as connection:
                    await connection.execute(DropSchema(schema, cascade=True))
            finally:
                await cleanup.dispose()
