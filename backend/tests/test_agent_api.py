"""HTTP integration tests for autonomous agent endpoints."""

import asyncio
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.agent.manager import AgentRunManager
from app.agent.runtime import ExecutionOutcome, ExecutionStats, TerminationReason
from app.database.repositories import SystemStateRepository
from app.database.session import transaction
from app.main import app
from app.scenarios.definitions import ScenarioType
from app.scenarios.simulator import inject_incident


@pytest_asyncio.fixture
async def api_client(isolated_database, monkeypatch):
    engine = MagicMock()
    started = asyncio.Event()
    stopped = asyncio.Event()

    async def execute():
        started.set()
        await stopped.wait()

        return ExecutionOutcome(
            reason=TerminationReason.CANCELLED,
            message="Execution stopped",
            stats=ExecutionStats(tool_calls=2),
            elapsed_seconds=0.1,
        )

    engine.run = AsyncMock(side_effect=execute)
    engine.request_stop.side_effect = stopped.set
    engine.budget.stats = ExecutionStats()
    engine.budget.elapsed_seconds = 0.1

    manager = AgentRunManager(engine_factory=lambda context: engine)
    monkeypatch.setattr("app.api.agent.agent_manager", manager)
    await manager.startup()
    transport = ASGITransport(app=app)

    try:
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            yield client, manager, started

    finally:
        await manager.shutdown()


async def prepare_incident():
    result = await inject_incident(ScenarioType.COMPOUND_INCIDENT, order_count=10)
    return result["incident_id"]


async def start_test_run(client):
    incident_id = await prepare_incident()
    response = await client.post("/api/agent/runs", json={"incident_id": incident_id})
    assert response.status_code == 202

    return response.json()


@pytest.mark.asyncio
async def test_start_run_endpoint(api_client):
    client, manager, started = api_client
    run = await start_test_run(client)
    await asyncio.wait_for(started.wait(), timeout=5)
    assert run["status"] == "running"
    assert manager.active_run_id == run["id"]


@pytest.mark.asyncio
async def test_missing_incident_returns_404(api_client):
    client, _, _ = api_client
    response = await client.post("/api/agent/runs", json={"incident_id": str(uuid4())})
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_invalid_incident_id_returns_422(api_client):
    client, _, _ = api_client
    response = await client.post("/api/agent/runs", json={"incident_id": "invalid"})
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_extra_request_fields_are_rejected(api_client):
    client, _, _ = api_client
    response = await client.post(
        "/api/agent/runs",
        json={
            "incident_id": str(uuid4()),
            "override_safety": True,
        },
    )
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_duplicate_run_returns_409(api_client):
    client, _, _ = api_client
    run = await start_test_run(client)
    response = await client.post(
        "/api/agent/runs", json={"incident_id": run["incident_id"]}
    )
    assert response.status_code == 409


@pytest.mark.asyncio
async def test_kill_switch_blocks_start(api_client):
    client, _, _ = api_client
    incident_id = await prepare_incident()

    async with transaction() as session:
        await SystemStateRepository.set(session, "kill_switch", "true")

    response = await client.post("/api/agent/runs", json={"incident_id": incident_id})
    assert response.status_code == 409


@pytest.mark.asyncio
async def test_list_runs_endpoint(api_client):
    client, _, _ = api_client
    run = await start_test_run(client)
    response = await client.get("/api/agent/runs")
    assert response.status_code == 200
    assert len(response.json()) == 1
    assert response.json()[0]["id"] == run["id"]


@pytest.mark.asyncio
async def test_list_runs_by_incident(api_client):
    client, _, _ = api_client
    run = await start_test_run(client)
    response = await client.get(
        "/api/agent/runs", params={"incident_id": run["incident_id"]}
    )
    assert response.status_code == 200
    assert len(response.json()) == 1

    response = await client.get("/api/agent/runs", params={"incident_id": str(uuid4())})
    assert response.json() == []


@pytest.mark.asyncio
async def test_active_run_endpoint(api_client):
    client, _, _ = api_client
    run = await start_test_run(client)
    response = await client.get("/api/agent/runs/active")
    assert response.status_code == 200

    data = response.json()
    assert data["active"] is True
    assert data["runtime_running"] is True
    assert data["runtime_run_id"] == run["id"]
    assert data["run"]["id"] == run["id"]


@pytest.mark.asyncio
async def test_no_active_run(api_client):
    client, _, _ = api_client
    response = await client.get("/api/agent/runs/active")
    assert response.status_code == 200
    assert response.json()["active"] is False
    assert response.json()["run"] is None


@pytest.mark.asyncio
async def test_get_run_details(api_client):
    client, _, _ = api_client
    run = await start_test_run(client)
    response = await client.get(f"/api/agent/runs/{run['id']}")
    assert response.status_code == 200
    assert response.json()["id"] == run["id"]


@pytest.mark.asyncio
async def test_unknown_run_returns_404(api_client):
    client, _, _ = api_client
    response = await client.get(f"/api/agent/runs/{uuid4()}")
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_run_audit_endpoint(api_client):
    client, _, _ = api_client
    run = await start_test_run(client)
    response = await client.get(f"/api/agent/runs/{run['id']}/audit")
    assert response.status_code == 200

    events = response.json()
    assert len(events) >= 1
    assert events[0]["event_type"] == "agent_run_created"
    assert events[0]["run_id"] == run["id"]


@pytest.mark.asyncio
async def test_incremental_audit_polling(api_client):
    client, _, _ = api_client
    run = await start_test_run(client)
    endpoint = f"/api/agent/runs/{run['id']}/audit"
    response = await client.get(endpoint)
    last_id = response.json()[-1]["id"]
    response = await client.get(endpoint, params={"after_id": last_id})
    assert response.status_code == 200
    assert response.json() == []


@pytest.mark.asyncio
async def test_stop_run_endpoint(api_client):
    client, manager, started = api_client
    run = await start_test_run(client)
    await asyncio.wait_for(started.wait(), timeout=5)
    response = await client.post(f"/api/agent/runs/{run['id']}/stop")
    assert response.status_code == 202
    assert response.json()["stop_requested"]

    result = await manager.wait_for_run(run["id"], timeout=5)
    assert result["status"] == "stopped"


@pytest.mark.asyncio
async def test_stop_unknown_run_returns_404(api_client):
    client, _, _ = api_client
    response = await client.post(f"/api/agent/runs/{uuid4()}/stop")
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_stop_terminal_run_returns_409(api_client):
    client, manager, _ = api_client
    run = await start_test_run(client)
    endpoint = f"/api/agent/runs/{run['id']}/stop"
    await client.post(endpoint)
    await manager.wait_for_run(run["id"], timeout=5)
    response = await client.post(endpoint)
    assert response.status_code == 409


@pytest.mark.asyncio
async def test_invalid_limit_returns_422(api_client):
    client, _, _ = api_client
    response = await client.get("/api/agent/runs", params={"limit": 1001})
    assert response.status_code == 422
