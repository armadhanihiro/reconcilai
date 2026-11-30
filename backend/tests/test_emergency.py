"""Integration tests for emergency cancellation and persistent safety."""

import asyncio
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.agent.engine import AutonomousAgentEngine
from app.agent.manager import AgentRunManager
from app.agent.repository import AgentRunConflictError
from app.database.audit import get_events
from app.environment.metrics import get_metrics
from app.environment.orders import create_order
from app.environment.processor import acknowledge_transaction, commit_transaction
from app.environment.queue import claim_next_job
from app.environment.worker import TransactionWorker
from app.main import app
from app.safety.emergency import EmergencyConflictError, EmergencyController
from app.scenarios.definitions import ScenarioType
from app.scenarios.simulator import inject_incident
from app.tools.factory import create_agent_registry


@pytest_asyncio.fixture
async def emergency_environment(isolated_database, monkeypatch):
    provider = AsyncMock()
    entered = asyncio.Event()
    cancelled = asyncio.Event()

    async def pending_generation(message):
        entered.set()

        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    provider.start.side_effect = pending_generation

    def factory(context):
        return AutonomousAgentEngine(
            provider=provider, registry=create_agent_registry(), context=context
        )

    manager = AgentRunManager(engine_factory=factory)
    local_worker = TransactionWorker()
    controller = EmergencyController()
    monkeypatch.setattr("app.safety.emergency.agent_manager", manager)
    monkeypatch.setattr("app.safety.emergency.worker", local_worker)
    monkeypatch.setattr("app.api.safety.emergency_controller", controller)
    await manager.startup()

    try:
        yield {
            "manager": manager,
            "worker": local_worker,
            "controller": controller,
            "provider": provider,
            "entered": entered,
            "cancelled": cancelled,
        }

    finally:
        await manager.shutdown()
        await local_worker.stop()


@pytest.mark.asyncio
async def test_emergency_latch_is_persistent(emergency_environment):
    env = emergency_environment
    result = await env["controller"].activate("Operator emergency stop")
    assert result["kill_switch"] is True
    assert result["worker_enabled"] is False
    assert result["worker_running"] is False

    # A new controller reads the same persisted state.
    status = await EmergencyController().status()
    assert status["kill_switch"] is True
    assert status["manual_reset_required"] is True


@pytest.mark.asyncio
async def test_emergency_cancels_pending_provider_call(emergency_environment):
    env = emergency_environment
    incident = await inject_incident(ScenarioType.DEAD_WORKER, order_count=3)
    run = await env["manager"].start_run(incident["incident_id"])
    await asyncio.wait_for(env["entered"].wait(), timeout=5)
    await env["controller"].activate("Stop active autonomous recovery")
    await asyncio.wait_for(env["cancelled"].wait(), timeout=5)

    result = await env["manager"].wait_for_run(run["id"], timeout=5)
    assert result["status"] == "stopped"

    events = await get_events(run_id=run["id"], limit=100)
    final_event = next(
        event for event in events if event["event_type"] == "agent_run_finalized"
    )
    assert final_event["payload"]["termination_reason"] == "kill_switch"
    assert final_event["payload"]["verified_success"] is False

    env["provider"].respond.assert_not_awaited()


@pytest.mark.asyncio
async def test_emergency_cancels_worker_runtime(emergency_environment):
    env = emergency_environment
    entered = asyncio.Event()
    cancelled = asyncio.Event()

    async def pending_processing():
        entered.set()

        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    env["worker"].run_once = pending_processing
    await env["worker"].start()
    await asyncio.wait_for(entered.wait(), timeout=5)
    await env["controller"].activate("Stop transaction processing")

    assert cancelled.is_set()
    assert not env["worker"].is_running


@pytest.mark.asyncio
async def test_emergency_blocks_new_agent_run(emergency_environment):
    env = emergency_environment
    incident = await inject_incident(ScenarioType.DEAD_WORKER, order_count=3)
    await env["controller"].activate("Emergency maintenance")

    with pytest.raises(AgentRunConflictError):
        await env["manager"].start_run(incident["incident_id"])


@pytest.mark.asyncio
async def test_emergency_preserves_committed_transactions(emergency_environment):
    env = emergency_environment
    await inject_incident(ScenarioType.LOST_ACKNOWLEDGEMENT, order_count=3)

    before = await get_metrics()
    await env["controller"].activate("Preserve committed transaction state")

    after = await get_metrics()
    assert before["ledger"] == after["ledger"]
    assert before["orders"] == after["orders"]
    assert before["jobs"] == after["jobs"]
    assert after["duplicate_transactions"] == 0


@pytest.mark.asyncio
async def test_reset_does_not_resume_processing(emergency_environment):
    env = emergency_environment
    await env["controller"].activate("Operator emergency stop")

    result = await env["controller"].reset("Operator reviewed emergency state")
    assert result["kill_switch"] is False
    assert result["worker_enabled"] is False
    assert result["agent_running"] is False
    assert result["active_run_id"] is None


@pytest.mark.asyncio
async def test_reset_without_emergency_is_rejected(emergency_environment):
    env = emergency_environment

    with pytest.raises(EmergencyConflictError):
        await env["controller"].reset("Invalid reset request")


@pytest.mark.asyncio
async def test_emergency_activation_is_idempotent(emergency_environment):
    env = emergency_environment
    await env["controller"].activate("Initial emergency stop")

    result = await env["controller"].activate("Repeated emergency stop")
    assert result["kill_switch"] is True
    assert result["worker_running"] is False


@pytest.mark.asyncio
async def test_emergency_audit_trail(emergency_environment):
    env = emergency_environment
    await env["controller"].activate("Emergency audit test")
    await env["controller"].reset("Manual operator reset")

    events = await get_events(limit=100)
    event_types = [event["event_type"] for event in events]
    assert "kill_switch_activated" in event_types
    assert "emergency_stop_dispatched" in event_types
    assert "kill_switch_reset" in event_types


@pytest.mark.asyncio
async def test_emergency_http_endpoints(emergency_environment):
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get("/api/safety/status")
        assert response.status_code == 200
        assert response.json()["kill_switch"] is False

        response = await client.post(
            "/api/safety/kill-switch", json={"reason": "Emergency API test"}
        )
        assert response.status_code == 200
        assert response.json()["kill_switch"] is True

        response = await client.post(
            "/api/safety/reset", json={"reason": "Manual API reset"}
        )
        assert response.status_code == 200
        assert response.json()["kill_switch"] is False
        assert response.json()["worker_enabled"] is False


@pytest.mark.asyncio
async def test_invalid_emergency_request_rejected(emergency_environment):
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/api/safety/kill-switch", json={"reason": "", "unexpected": True}
        )
        assert response.status_code == 422


def test_agent_cannot_access_emergency_controls():
    names = {tool.name for tool in create_agent_registry().list_tools()}
    assert "kill_switch" not in names
    assert "reset_kill_switch" not in names
    assert "emergency_stop" not in names


@pytest.mark.asyncio
async def test_emergency_between_commit_and_acknowledgement(emergency_environment):
    env = emergency_environment
    order = await create_order(amount_cents=2500)
    lease = await claim_next_job()
    assert lease is not None
    assert lease.order_id == order["order_id"]

    committed = await commit_transaction(lease)
    assert committed is not None
    assert committed.reused is False

    before = await get_metrics()
    assert before["ledger"]["committed_transactions"] == 1
    assert before["orders"]["pending"] == 1
    assert before["uncertain_transactions"] == 1

    await env["controller"].activate(
        "Emergency stop between commit and acknowledgement"
    )

    acknowledged = await acknowledge_transaction(lease)
    assert acknowledged is False

    after = await get_metrics()
    assert after["kill_switch"] is True
    assert after["ledger"] == before["ledger"]
    assert after["orders"] == before["orders"]
    assert after["jobs"] == before["jobs"]
    assert after["duplicate_transactions"] == 0
    assert after["uncertain_transactions"] == 1


@pytest.mark.asyncio
async def test_emergency_after_claim_prevents_commit(emergency_environment):
    env = emergency_environment
    await create_order(amount_cents=1500)

    lease = await claim_next_job()
    assert lease is not None

    await env["controller"].activate("Emergency stop before transaction commit")

    result = await commit_transaction(lease)
    assert result is None

    metrics = await get_metrics()
    assert metrics["kill_switch"] is True
    assert metrics["ledger"]["committed_transactions"] == 0
    assert metrics["orders"]["pending"] == 1
    assert metrics["jobs"]["processing"] == 1
    assert metrics["duplicate_transactions"] == 0
