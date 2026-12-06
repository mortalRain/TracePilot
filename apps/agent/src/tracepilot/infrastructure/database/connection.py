from sqlalchemy import URL
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)


def create_pool(url: URL) -> AsyncEngine:
    return create_async_engine(
        url, pool_size=3, max_overflow=0, pool_pre_ping=True, hide_parameters=True
    )


def sessions(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)
