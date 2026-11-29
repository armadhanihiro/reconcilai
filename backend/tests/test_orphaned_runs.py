"""Tests for safe startup reconciliation."""

import pytest

from app.agent.manager import AgentRunManager
from app.agent.monitoring import get_run_monitoring
from app.agent.repository import (
    create_agent_run,
    get_active_agent_run,
    get_agent_run,
    reconcile_orphaned_runs,
    update_run_progress,
)
from app.database.audit import get_events
from app.database.models import Incident
from app.database.session import read_snapshot
from app.environment.metrics import get_metrics
from app.scenarios.definitions import ScenarioType
from app.scenarios.simulator import inject_incident


async def prepare_orphaned_run():
    incident = await inject_incident(ScenarioType.COMPOUND_INCIDENT, order_count=10)
    run = await create_agent_run(incident["incident_id"])

    return incident, run


@pytest.mark.asyncio
async def test_no_orphaned_runs(isolated_database):
    assert await reconcile_orphaned_runs() == []


@pytest.mark.asyncio
async def test_orphaned_run_is_failed(isolated_database):
    _, run = await prepare_orphaned_run()
    reconciled = await reconcile_orphaned_runs()
    assert len(reconciled) == 1
    assert reconciled[0]["id"] == run["id"]

    persisted = await get_agent_run(run["id"])
    assert persisted["status"] == "failed"
    assert persisted["finished_at"] is not None
    assert await get_active_agent_run() is None


@pytest.mark.asyncio
async def test_incident_is_escalated(isolated_database):
    incident, _ = await prepare_orphaned_run()
    await reconcile_orphaned_runs()
    async with read_snapshot() as session:
        persisted = await session.get(Incident, incident["incident_id"])
        assert persisted.status == "escalated"


@pytest.mark.asyncio
async def test_business_metrics_preserved(isolated_database):
    await prepare_orphaned_run()

    before = await get_metrics()
    await reconcile_orphaned_runs()
    after = await get_metrics()

    assert before == after


@pytest.mark.asyncio
async def test_progress_preserved(isolated_database):
    _, run = await prepare_orphaned_run()
    await update_run_progress(run["id"], step_count=7)
    await reconcile_orphaned_runs()

    persisted = await get_agent_run(run["id"])
    assert persisted["step_count"] == 7
    assert persisted["recovery_count"] == run["recovery_count"]


@pytest.mark.asyncio
async def test_reconciliation_is_idempotent(isolated_database):
    _, run = await prepare_orphaned_run()
    first = await reconcile_orphaned_runs()
    second = await reconcile_orphaned_runs()
    assert len(first) == 1
    assert second == []

    events = await get_events(run_id=run["id"])
    event_types = [event["event_type"] for event in events]
    assert event_types.count("orphaned_run_reconciled") == 1
    assert event_types.count("agent_run_finalized") == 1


@pytest.mark.asyncio
async def test_orphaned_run_monitoring(isolated_database):
    _, run = await prepare_orphaned_run()
    await reconcile_orphaned_runs()

    monitoring = await get_run_monitoring(run["id"])
    assert monitoring["phase"] == "failed"
    assert monitoring["termination_reason"] == "orphaned_run"
    assert monitoring["verified_success"] is False
    assert monitoring["current_tool"] is None


@pytest.mark.asyncio
async def test_manager_startup_reconciles_runs(isolated_database):
    _, run = await prepare_orphaned_run()
    manager = AgentRunManager()
    await manager.startup()

    persisted = await get_agent_run(run["id"])
    assert persisted["status"] == "failed"
    assert manager.is_running is False
    assert manager.active_run_id is None
    await manager.shutdown()
