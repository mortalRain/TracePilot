from datetime import timedelta
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from tracepilot.api.main import create_app
from tracepilot.core.errors import LeaseLost
from tracepilot.domain.evidence import LogEvidence, identity
from tracepilot.domain.models import (
    DiagnosticReport,
    EvidenceRef,
    InvestigationInput,
    RunInput,
    RunStatus,
)
from tracepilot.infrastructure.database.schema import EvidenceRow
from tracepilot.infrastructure.queue.store import Claim
from tracepilot.infrastructure.telemetry.adapters import TelemetryAdapters
from tracepilot.worker.processor import process_claim

pytestmark = pytest.mark.postgres


async def test_evidence_lease_atomicity_and_pagination(postgres_store):
    store = postgres_store
    inv = await store.create_investigation(
        InvestigationInput(target_service="checkout", symptom_summary="test")
    )
    run = await store.submit(inv.investigation_id, "evidence", RunInput(), uuid4())
    claim = await store.claim()
    assert claim is not None
    items = []
    for sample in ("first", "second"):
        evidence_id, digest = identity(run.run_id, "loki", sample)
        items.append(
            LogEvidence(
                evidence_id=evidence_id,
                run_id=run.run_id,
                fingerprint=digest,
                body_fingerprint=digest,
                observed_at=claim.context.time_range.end,
                service_name="checkout",
                severity_text="INFO",
            )
        )
    report = DiagnosticReport(
        context=claim.context,
        execution_status=RunStatus.SUCCEEDED,
        evidence_refs=[
            EvidenceRef(evidence_id=i.evidence_id, source="loki", reference_id=i.fingerprint)
            for i in items
        ],
        evidence_counts={"loki": 2},
        correlations=[],
        findings=[],
        hypotheses=[],
        errors=[],
    )
    with pytest.raises(LeaseLost):
        await store.finish(Claim(claim.context, uuid4(), claim.attempt), report, items)
    # Inconsistent reference set forces the entire transaction to roll back.
    with pytest.raises(ValueError):
        await store.finish(claim, report, items[:1])
    collision = items[1].model_copy(update={"evidence_id": items[0].evidence_id})
    conflicting_report = report.model_copy(
        update={
            "evidence_refs": [
                report.evidence_refs[0],
                EvidenceRef(
                    evidence_id=collision.evidence_id,
                    source="loki",
                    reference_id=collision.fingerprint,
                ),
            ]
        }
    )
    with pytest.raises(IntegrityError):
        await store.finish(claim, conflicting_report, [items[0], collision])
    async with store.sessions() as session:
        assert await session.scalar(select(func.count()).select_from(EvidenceRow)) == 0
    assert (await store.run(run.run_id)).status == RunStatus.RUNNING

    await store.finish(claim, report, [*items, items[0]])
    with pytest.raises(LeaseLost):
        await store.finish(claim, report, items)
    assert (await store.run(run.run_id)).status == RunStatus.SUCCEEDED
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(store)), base_url="http://test"
    ) as c:
        path = f"/api/v1/runs/{run.run_id}/evidence"
        a = (await c.get(path, params={"limit": 1, "source": "loki"})).json()
        b = (
            await c.get(path, params={"after": a["next_after"], "limit": 1, "source": "loki"})
        ).json()
        assert a["next_after"] == 1 and b["next_after"] is None
        assert [a["items"][0]["evidence_id"], b["items"][0]["evidence_id"]] == [
            str(i.evidence_id) for i in items
        ]
        assert (await c.get(path, params={"source": "jaeger"})).json()["items"] == []
        assert (await c.get(path, params={"limit": 101})).status_code == 422
        assert (await c.get(path, params={"source": "fixture"})).status_code == 422
        missing = await c.get(f"/api/v1/runs/{uuid4()}/evidence")
        assert missing.status_code == 404


async def test_worker_commits_only_successful_source_on_partial_failure(postgres_store):
    store = postgres_store
    inv = await store.create_investigation(
        InvestigationInput(target_service="checkout", symptom_summary="bounded partial query")
    )
    run = await store.submit(inv.investigation_id, "partial", RunInput(), uuid4())
    claim = await store.claim()
    assert claim is not None
    timestamp = claim.context.time_range.start + timedelta(seconds=15)
    stamp = str(round(timestamp.timestamp() * 1e6) * 1000)

    def respond(request):
        if request.url.host == "jaeger":
            return httpx.Response(503)
        if request.url.host == "prometheus":
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "data": {
                        "resultType": "matrix",
                        "result": [],
                    },
                },
            )
        return httpx.Response(
            200,
            json={
                "status": "success",
                "data": {
                    "resultType": "streams",
                    "result": [
                        {
                            "stream": {
                                "service_namespace": "tracepilot",
                                "service_name": "checkout",
                                "severity_text": "INFO",
                            },
                            "values": [[stamp, "private body A"], [stamp, "private body B"]],
                        },
                    ],
                },
            },
        )

    async with TelemetryAdapters(httpx.MockTransport(respond)) as provider:
        await process_claim(store, claim, provider)
    persisted = await store.run(run.run_id)
    report = persisted.result_json
    assert (
        persisted.status == RunStatus.BLOCKED
        and persisted.error_code == "JAEGER_TELEMETRY_UNAVAILABLE"
    )
    assert report is not None
    assert {source: outcome.status for source, outcome in report.source_results.items()} == {
        "jaeger": "UNAVAILABLE",
        "prometheus": "EMPTY",
        "loki": "OK",
    }
    assert report.evidence_counts == {"loki": 1}
    records = await store.evidence_page(run.run_id, 0, 20, None)
    assert len(records) == 1 and records[0][1].evidence_id == report.evidence_refs[0].evidence_id
    assert "private body" not in records[0][1].model_dump_json()
    assert (await store.events(run.run_id, 0, 100))[-1].event_type == "RUN_BLOCKED"
