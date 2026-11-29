"""Integration tests for persistent execution monitoring."""

from unittest.mock import AsyncMock

import pytest

from app.agent.engine import AutonomousAgentEngine
from app.agent.monitoring import get_run_monitoring
from app.agent.repository import create_agent_run, finalize_agent_run, get_agent_run
from app.agent.runtime import ExecutionOutcome, ExecutionStats, TerminationReason
from app.database.audit import get_events, record_event
from app.scenarios.definitions import ScenarioType
from app.scenarios.simulator import inject_incident
from app.tools.contracts import ToolContext
from app.tools.factory import create_agent_registry


async def prepare_run():
    incident = await inject_incident(ScenarioType.COMPOUND_INCIDENT, order_count=10)
    return await create_agent_run(incident["incident_id"])


@pytest.mark.asyncio
async def test_unknown_run_monitoring(isolated_database):
    assert await get_run_monitoring("missing") is None


@pytest.mark.asyncio
async def test_initial_monitoring_snapshot(isolated_database):
    run = await prepare_run()
    snapshot = await get_run_monitoring(run["id"])
    assert snapshot["run"]["id"] == run["id"]
    assert snapshot["phase"] == "initializing"
    assert snapshot["current_tool"] is None
    assert snapshot["decision_count"] == 0
    assert snapshot["verified_success"] is False


@pytest.mark.asyncio
async def test_tool_request_persists_progress(isolated_database):
    run = await prepare_run()
    engine = AutonomousAgentEngine(
        provider=AsyncMock(),
        registry=create_agent_registry(),
        context=ToolContext(run_id=run["id"], incident_id=run["incident_id"]),
    )

    await engine._record_tool_request(
        {
            "step": 1,
            "tool": "inspect_system",
            "arguments": {},
            "recovery": False,
        }
    )

    persisted = await get_agent_run(run["id"])
    assert persisted["step_count"] == 1

    events = await get_events(run_id=run["id"])
    assert events[-1]["event_type"] == "agent_tool_requested"

    snapshot = await get_run_monitoring(run["id"])
    assert snapshot["phase"] == "executing_tool"
    assert snapshot["current_tool"]["name"] == "inspect_system"


@pytest.mark.asyncio
async def test_decision_and_token_monitoring(isolated_database):
    run = await prepare_run()
    await record_event(
        event_type="agent_decision",
        payload={
            "summary": "Investigating expired leases",
            "model": "test-model",
            "fallback_used": True,
            "cumulative_usage": {
                "input_tokens": 100,
                "output_tokens": 20,
                "thinking_tokens": 10,
                "total_tokens": 130,
            },
        },
        run_id=run["id"],
    )

    snapshot = await get_run_monitoring(run["id"])
    assert snapshot["decision_count"] == 1
    assert snapshot["model"] == "test-model"
    assert snapshot["fallback_used"] is True
    assert snapshot["usage"]["total_tokens"] == 130


@pytest.mark.asyncio
async def test_tool_completion_monitoring(isolated_database):
    run = await prepare_run()
    await record_event(
        event_type="agent_tool_requested",
        payload={
            "step": 1,
            "tool": "inspect_system",
            "recovery": False,
        },
        run_id=run["id"],
    )

    await record_event(
        event_type="agent_tool_completed",
        payload={
            "step": 1,
            "tool": "inspect_system",
            "recovery": False,
            "result": {"success": True},
        },
        run_id=run["id"],
    )

    snapshot = await get_run_monitoring(run["id"])
    assert snapshot["successful_tools"] == 1
    assert snapshot["current_tool"] is None
    assert snapshot["last_tool"]["success"] is True


@pytest.mark.asyncio
async def test_failed_recovery_monitoring(isolated_database):
    run = await prepare_run()
    await record_event(
        event_type="agent_tool_requested",
        payload={
            "step": 1,
            "tool": "retry_jobs",
            "recovery": True,
        },
        run_id=run["id"],
    )

    await record_event(
        event_type="agent_tool_completed",
        payload={
            "step": 1,
            "tool": "retry_jobs",
            "recovery": True,
            "result": {"success": False},
        },
        run_id=run["id"],
    )

    snapshot = await get_run_monitoring(run["id"])
    assert snapshot["failed_tools"] == 1
    assert snapshot["recovery_attempts"] == 1
    assert snapshot["successful_recoveries"] == 0


@pytest.mark.asyncio
async def test_terminal_monitoring_snapshot(isolated_database):
    run = await prepare_run()
    await finalize_agent_run(
        run["id"],
        ExecutionOutcome(
            reason=TerminationReason.CANCELLED,
            message="Execution cancelled",
            stats=ExecutionStats(),
            elapsed_seconds=1.0,
        ),
    )

    snapshot = await get_run_monitoring(run["id"])
    assert snapshot["phase"] == "stopped"
    assert snapshot["termination_reason"] == "cancelled"
    assert snapshot["current_tool"] is None
    assert snapshot["verified_success"] is False
