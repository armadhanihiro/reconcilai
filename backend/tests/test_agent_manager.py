"""Integration tests for background agent run management."""

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.agent.manager import AgentRunManager
from app.agent.repository import (
    AgentRunConflictError,
    get_active_agent_run,
    get_agent_run,
)
from app.agent.runtime import ExecutionOutcome, ExecutionStats, TerminationReason
from app.scenarios.definitions import ScenarioType
from app.scenarios.simulator import inject_incident


async def prepare_incident():
    result = await inject_incident(ScenarioType.COMPOUND_INCIDENT, order_count=10)
    return result["incident_id"]


def make_outcome(reason=TerminationReason.VERIFICATION_REQUIRED):
    return ExecutionOutcome(
        reason=reason,
        message="Test execution finished",
        stats=ExecutionStats(tool_calls=3),
        elapsed_seconds=0.1,
    )


def make_engine():
    engine = MagicMock()
    engine.run = AsyncMock(return_value=make_outcome())
    engine.budget.stats = ExecutionStats()
    engine.budget.elapsed_seconds = 0.1

    return engine


def make_blocking_engine():
    engine = make_engine()
    started = asyncio.Event()
    stopped = asyncio.Event()

    async def execute():
        started.set()
        await stopped.wait()
        return make_outcome(TerminationReason.CANCELLED)

    engine.run.side_effect = execute
    engine.request_stop.side_effect = stopped.set
    return engine, started, stopped


@pytest.mark.asyncio
async def test_background_execution_finalizes_run(isolated_database):
    incident_id = await prepare_incident()
    engine = make_engine()
    manager = AgentRunManager(engine_factory=lambda context: engine)

    try:
        run = await manager.start_run(incident_id)
        assert run["status"] == "running"

        result = await manager.wait_for_run(run["id"], timeout=5)
        assert result["status"] == "escalated"
        assert result["step_count"] == 3
        assert result["finished_at"] is not None

        engine.run.assert_awaited_once()
        assert not manager.is_running
        assert await get_active_agent_run() is None

    finally:
        await manager.shutdown()


@pytest.mark.asyncio
async def test_manager_passes_correct_context(isolated_database):
    incident_id = await prepare_incident()
    engine = make_engine()
    factory = MagicMock(return_value=engine)
    manager = AgentRunManager(engine_factory=factory)

    try:
        run = await manager.start_run(incident_id)
        await manager.wait_for_run(run["id"], timeout=5)
        context = factory.call_args.args[0]
        assert context.run_id == run["id"]
        assert context.incident_id == incident_id

    finally:
        await manager.shutdown()


@pytest.mark.asyncio
async def test_duplicate_execution_is_rejected(isolated_database):
    incident_id = await prepare_incident()
    engine, started, _ = make_blocking_engine()
    manager = AgentRunManager(engine_factory=lambda context: engine)

    try:
        run = await manager.start_run(incident_id)
        await asyncio.wait_for(started.wait(), timeout=5)
        assert manager.is_running
        assert manager.active_run_id == run["id"]

        with pytest.raises(AgentRunConflictError):
            await manager.start_run(incident_id)

    finally:
        await manager.shutdown()


@pytest.mark.asyncio
async def test_stop_request_terminates_execution(isolated_database):
    incident_id = await prepare_incident()
    engine, started, _ = make_blocking_engine()
    manager = AgentRunManager(engine_factory=lambda context: engine)

    try:
        run = await manager.start_run(incident_id)
        await asyncio.wait_for(started.wait(), timeout=5)
        response = await manager.stop_run(run["id"])
        assert response["stop_requested"]

        result = await manager.wait_for_run(run["id"], timeout=5)
        assert result["status"] == "stopped"
        assert not manager.is_running

        engine.request_stop.assert_called_once()

    finally:
        await manager.shutdown()


@pytest.mark.asyncio
async def test_stop_unknown_run_is_rejected(isolated_database):
    manager = AgentRunManager()

    try:
        with pytest.raises(AgentRunConflictError):
            await manager.stop_run("unknown-run")

    finally:
        await manager.shutdown()


@pytest.mark.asyncio
async def test_initialization_failure_finalizes_run(isolated_database):
    incident_id = await prepare_incident()
    factory = MagicMock(side_effect=RuntimeError("Provider initialization failed"))
    manager = AgentRunManager(engine_factory=factory)

    try:
        with pytest.raises(AgentRunConflictError):
            await manager.start_run(incident_id)

        assert not manager.is_running
        assert await get_active_agent_run() is None

        from app.agent.repository import list_agent_runs

        runs = await list_agent_runs(incident_id=incident_id)
        assert len(runs) == 1
        assert runs[0]["status"] == "failed"

    finally:
        await manager.shutdown()


@pytest.mark.asyncio
async def test_execution_exception_finalizes_run(isolated_database):
    incident_id = await prepare_incident()
    engine = make_engine()
    engine.run.side_effect = RuntimeError("Unexpected execution failure")
    manager = AgentRunManager(engine_factory=lambda context: engine)

    try:
        run = await manager.start_run(incident_id)
        result = await manager.wait_for_run(run["id"], timeout=5)
        assert result["status"] == "failed"
        assert result["finished_at"] is not None

    finally:
        await manager.shutdown()


@pytest.mark.asyncio
async def test_wait_timeout_does_not_cancel_agent(isolated_database):
    incident_id = await prepare_incident()
    engine, started, _ = make_blocking_engine()
    manager = AgentRunManager(engine_factory=lambda context: engine)

    try:
        run = await manager.start_run(incident_id)
        await asyncio.wait_for(started.wait(), timeout=5)

        with pytest.raises(TimeoutError):
            await manager.wait_for_run(run["id"], timeout=0.01)

        assert manager.is_running

        persisted = await get_agent_run(run["id"])
        assert persisted["status"] == "running"

    finally:
        await manager.shutdown()


@pytest.mark.asyncio
async def test_shutdown_stops_active_execution(isolated_database):
    incident_id = await prepare_incident()
    engine, started, _ = make_blocking_engine()
    manager = AgentRunManager(engine_factory=lambda context: engine)
    run = await manager.start_run(incident_id)

    try:
        await asyncio.wait_for(started.wait(), timeout=5)

    finally:
        await manager.shutdown()

    result = await get_agent_run(run["id"])
    assert result["status"] == "stopped"
    assert not manager.is_running


@pytest.mark.asyncio
async def test_shutdown_blocks_new_execution(isolated_database):
    incident_id = await prepare_incident()
    manager = AgentRunManager()
    await manager.shutdown()

    with pytest.raises(AgentRunConflictError):
        await manager.start_run(incident_id)

    assert await get_active_agent_run() is None
