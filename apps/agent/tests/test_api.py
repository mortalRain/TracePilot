import httpx
import pytest

from tracepilot.api.main import create_app

pytestmark = pytest.mark.postgres


async def test_api_integrates_with_queue(postgres_store):
    app = create_app(postgres_store)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        assert (await client.get("/health/live")).status_code == 200
        assert (await client.get("/health/ready")).status_code == 200
        assert (
            await client.get("/health/live", headers={"Host": "untrusted.invalid"})
        ).status_code == 400
        inv = await client.post(
            "/api/v1/investigations", json={"target_service": "ad", "symptom_summary": "synthetic"}
        )
        assert inv.status_code == 201
        path = "/api/v1/investigations/" + inv.json()["investigation_id"]
        assert (await client.get(path)).status_code == 200
        headers = {"Idempotency-Key": "same-request"}
        first = await client.post(path + "/runs", headers=headers, json={})
        second = await client.post(path + "/runs", headers=headers, json={})
        assert first.status_code == second.status_code == 202
        assert first.json()["run_id"] == second.json()["run_id"]
        assert first.headers["x-correlation-id"] == first.json()["correlation_id"]
        assert (
            await client.post(path + "/runs", headers=headers, json={"query_budget": {"traces": 5}})
        ).status_code == 409
        assert (
            await client.post(
                path + "/runs", headers=headers, json={"query_budget": {"traces": 51}}
            )
        ).status_code == 422
        bad = await client.post(
            "/api/v1/investigations",
            json={
                "target_service": "ad",
                "symptom_summary": "synthetic",
                "time_range": {"start": "2026-01-01T00:00:00", "end": "2026-01-02T00:00:00Z"},
            },
        )
        assert bad.status_code == 422 and bad.json()["error"]["code"] == "INVALID_REQUEST"
        run = "/api/v1/runs/" + first.json()["run_id"]
        assert (await client.get(run)).json()["status"] == "QUEUED"
        assert (await client.get(run + "/events?limit=1")).json()["items"][0][
            "event_type"
        ] == "RUN_CREATED"
        assert (await client.get(run + "/events?after=1")).json()["items"] == []
        assert (
            await client.get("/api/v1/runs/00000000-0000-0000-0000-000000000000")
        ).status_code == 404
