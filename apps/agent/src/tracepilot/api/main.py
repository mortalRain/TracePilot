import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import FastAPI, Header, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import text
from starlette.exceptions import HTTPException

from tracepilot.core.config import WorkerSettings, database_url
from tracepilot.core.errors import IdempotencyConflict, NotFound
from tracepilot.domain.evidence import EvidenceRecord
from tracepilot.domain.models import (
    Contract,
    EventView,
    Investigation,
    InvestigationCreate,
    RealSource,
    RunInput,
    RunView,
)
from tracepilot.infrastructure.database.connection import create_pool, sessions
from tracepilot.infrastructure.queue.store import RunStore

LOG = logging.getLogger(__name__)


class EvidencePage(Contract):
    items: list[EvidenceRecord]
    next_after: int | None


class EventPage(Contract):
    items: list[EventView]
    next_after: int | None


def safe_id(value: str | None) -> UUID:
    if value and len(value) == 36:
        try:
            return UUID(value)
        except ValueError:
            pass
    return uuid4()


def error_response(request: Request, status: int, code: str) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content={
            "error": {
                "code": code,
                "request_id": str(request.state.request_id),
                "correlation_id": str(request.state.correlation_id),
            }
        },
    )


def create_app(injected: RunStore | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if injected is not None:
            app.state.store = injected
            yield
            return
        engine = create_pool(database_url())
        app.state.store = RunStore(sessions(engine), WorkerSettings())
        try:
            yield
        finally:
            await engine.dispose()

    app = FastAPI(title="TracePilot Agent", lifespan=lifespan, debug=False)
    if injected is not None:
        app.state.store = injected

    @app.middleware("http")
    async def request_ids(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        request.state.request_id = safe_id(request.headers.get("x-request-id"))
        request.state.correlation_id = safe_id(request.headers.get("x-correlation-id"))
        host = request.headers.get("host", "").split(":", 1)[0].lower()
        allowed = {"127.0.0.1", "localhost", "agent-api"}
        if injected is not None:
            allowed.add("test")
        try:
            response = (
                await call_next(request)
                if host in allowed
                else error_response(request, 400, "INVALID_HOST")
            )
        except Exception:
            LOG.error("request_failed request_id=%s", request.state.request_id)
            response = error_response(request, 500, "INTERNAL_ERROR")
        response.headers["x-request-id"] = str(request.state.request_id)
        response.headers.setdefault("x-correlation-id", str(request.state.correlation_id))
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid(request: Request, exc: RequestValidationError) -> JSONResponse:
        return error_response(request, 422, "INVALID_REQUEST")

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException) -> JSONResponse:
        response = error_response(request, exc.status_code, f"HTTP_{exc.status_code}")
        return response

    @app.exception_handler(NotFound)
    async def missing(request: Request, exc: NotFound) -> JSONResponse:
        return error_response(request, 404, "NOT_FOUND")

    @app.exception_handler(IdempotencyConflict)
    async def conflict(request: Request, exc: IdempotencyConflict) -> JSONResponse:
        return error_response(request, 409, "IDEMPOTENCY_CONFLICT")

    def store(request: Request) -> RunStore:
        result = request.app.state.store
        if not isinstance(result, RunStore):
            raise RuntimeError("Run store unavailable")
        return result

    @app.get("/health/live")
    async def live() -> dict[str, str]:
        return {"status": "live"}

    @app.get("/health/ready", response_model=None)
    async def ready(request: Request) -> Response:
        try:
            async with store(request).sessions() as session:
                revision = await session.scalar(text("SELECT version_num FROM alembic_version"))
                if revision == "0003_model_call_budget":
                    return JSONResponse({"status": "ready"})
        except Exception:
            LOG.warning("database_not_ready")
        return error_response(request, 503, "DATABASE_NOT_READY")

    @app.post("/api/v1/investigations", status_code=201)
    async def create_investigation(request: Request, data: InvestigationCreate) -> Investigation:
        return await store(request).create_investigation(data)

    @app.get("/api/v1/investigations/{investigation_id}")
    async def read_investigation(request: Request, investigation_id: UUID) -> Investigation:
        return await store(request).investigation(investigation_id)

    @app.post("/api/v1/investigations/{investigation_id}/runs", status_code=202)
    async def submit_run(
        request: Request,
        response: Response,
        investigation_id: UUID,
        idempotency_key: Annotated[
            str, Header(min_length=1, max_length=128, pattern=r"^[\x21-\x7e]+$")
        ],
        data: RunInput | None = None,
    ) -> RunView:
        result = await store(request).submit(
            investigation_id, idempotency_key, data or RunInput(), request.state.correlation_id
        )
        response.headers["x-correlation-id"] = str(result.correlation_id)
        return result

    @app.get("/api/v1/runs/{run_id}")
    async def read_run(request: Request, response: Response, run_id: UUID) -> RunView:
        result = await store(request).run(run_id)
        response.headers["x-correlation-id"] = str(result.correlation_id)
        return result

    @app.get("/api/v1/runs/{run_id}/evidence")
    async def read_evidence(
        request: Request,
        response: Response,
        run_id: UUID,
        after: Annotated[int, Query(ge=0, le=9223372036854775807)] = 0,
        limit: Annotated[int, Query(ge=1, le=100)] = 50,
        source: RealSource | None = None,
    ) -> EvidencePage:
        run = await store(request).run(run_id)
        response.headers["x-correlation-id"] = str(run.correlation_id)
        rows = await store(request).evidence_page(run_id, after, limit + 1, source)
        return EvidencePage(
            items=[item for _, item in rows[:limit]],
            next_after=rows[limit - 1][0] if len(rows) > limit else None,
        )

    @app.get("/api/v1/runs/{run_id}/events")
    async def read_events(
        request: Request,
        response: Response,
        run_id: UUID,
        after: Annotated[int, Query(ge=0, le=2147483647)] = 0,
        limit: Annotated[int, Query(ge=1, le=100)] = 50,
    ) -> EventPage:
        result = await store(request).run(run_id)
        response.headers["x-correlation-id"] = str(result.correlation_id)
        rows = await store(request).events(run_id, after, limit + 1)
        return EventPage(
            items=rows[:limit], next_after=rows[limit - 1].seq if len(rows) > limit else None
        )

    return app


app = create_app()
