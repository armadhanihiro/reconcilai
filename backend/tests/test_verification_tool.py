"""Tests for independent verification tool integration."""

import asyncio
from unittest.mock import AsyncMock

import pytest

from app.agent.contracts import AgentDecision, AgentToolCall
from app.agent.engine import AutonomousAgentEngine
from app.agent.repository import create_agent_run
from app.agent.runtime import ExecutionLimits, TerminationReason
from app.database.audit import get_events
from app.database.repositories import SystemStateRepository
from app.database.session import transaction
from app.environment.worker import worker
from app.scenarios.definitions import ScenarioType
from app.scenarios.simulator import inject_incident
from app.tools.contracts import RecoveryArguments, ToolCategory, ToolContext
from app.tools.factory import create_agent_registry
from app.tools.recovery import restart_worker
from tests.test_recovery import collect_inspection


async def prepare_context():
    incident = await inject_incident(ScenarioType.DEAD_WORKER, order_count=3)
    run = await create_agent_run(incident["incident_id"])

    return ToolContext(run_id=run["id"], incident_id=incident["incident_id"])


async def enable_worker(context):
    await collect_inspection(context, "inspect_worker")
    await restart_worker(
        RecoveryArguments(reason="Restore disabled transaction processing."), context
    )


async def drain_queue():
    for _ in range(3):
        await worker.run_once()


def verification_decision(wait_seconds=0):
    return AgentDecision(
        tool_calls=(
            AgentToolCall(
                name="request_verification", arguments={"wait_seconds": wait_seconds}
            ),
        )
    )


def make_engine(context, provider, limits=None):
    return AutonomousAgentEngine(
        provider=provider,
        registry=create_agent_registry(),
        context=context,
        limits=limits,
    )


def test_verification_tool_registered():
    registry = create_agent_registry()
    definition = registry.get("request_verification")
    assert definition is not None
    assert definition.category == ToolCategory.VERIFICATION
    assert len(registry.list_tools()) == 12


@pytest.mark.asyncio
async def test_unresolved_incident_returns_failed_report(isolated_database):
    context = await prepare_context()
    result = await create_agent_registry().execute(
        "request_verification", {"wait_seconds": 0}, context
    )
    assert result.success
    assert result.data["passed"] is False
    assert result.data["finalization_required"] is False
    assert result.data["verification_attempts"] == 1
    assert result.data["failed_checks"] > 0


@pytest.mark.asyncio
async def test_recovered_incident_returns_passed_report(isolated_database):
    context = await prepare_context()
    await enable_worker(context)
    await drain_queue()

    result = await create_agent_registry().execute(
        "request_verification", {"wait_seconds": 0}, context
    )
    assert result.success
    assert result.data["passed"] is True
    assert result.data["passed_checks"] == 6
    assert result.data["finalization_required"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "arguments",
    [
        {"wait_seconds": -1},
        {"wait_seconds": 31},
        {"wait_seconds": "10"},
        {"wait_seconds": True},
        {"unknown_argument": True},
    ],
)
async def test_invalid_verification_arguments_rejected(isolated_database, arguments):
    context = await prepare_context()
    result = await create_agent_registry().execute(
        "request_verification", arguments, context
    )
    assert not result.success
    assert result.error_code == "INVALID_ARGUMENTS"


@pytest.mark.asyncio
async def test_verification_waits_for_worker_progress(isolated_database):
    context = await prepare_context()
    await enable_worker(context)

    async def delayed_processing():
        await asyncio.sleep(0.7)
        await drain_queue()

    processing_task = asyncio.create_task(delayed_processing())

    try:
        result = await create_agent_registry().execute(
            "request_verification", {"wait_seconds": 5}, context
        )
    finally:
        await processing_task

    assert result.success
    assert result.data["passed"] is True
    assert result.data["verification_attempts"] >= 2


@pytest.mark.asyncio
async def test_verification_does_not_wait_for_disabled_worker(isolated_database):
    context = await prepare_context()
    result = await create_agent_registry().execute(
        "request_verification", {"wait_seconds": 30}, context
    )
    assert result.success
    assert result.data["passed"] is False
    assert result.data["verification_attempts"] == 1


@pytest.mark.asyncio
async def test_verification_persists_independent_audit(isolated_database):
    context = await prepare_context()
    await create_agent_registry().execute(
        "request_verification",
        {"wait_seconds": 0},
        context,
    )

    events = await get_events(run_id=context.run_id, limit=100)
    verification_events = [
        event for event in events if event["event_type"].startswith("verification_")
    ]
    assert [event["event_type"] for event in verification_events] == [
        "verification_started",
        "verification_completed",
    ]

    report = verification_events[-1]["payload"]
    assert report["passed"] is False
    assert report["total_checks"] == 6


@pytest.mark.asyncio
async def test_failed_verification_returns_feedback_to_provider(isolated_database):
    context = await prepare_context()
    provider = AsyncMock()
    provider.start.return_value = verification_decision()
    provider.respond.return_value = AgentDecision(
        text="Unresolved business incident requires escalation."
    )
    engine = make_engine(context, provider)
    outcome = await engine.run()
    assert outcome.reason == TerminationReason.VERIFICATION_REQUIRED
    assert outcome.stats.tool_calls == 1
    assert outcome.stats.recovery_attempts == 0

    results = provider.respond.await_args.args[0]
    assert results[0].success
    assert results[0].data["passed"] is False


@pytest.mark.asyncio
async def test_passed_verification_stops_further_model_calls(isolated_database):
    context = await prepare_context()
    await enable_worker(context)
    await drain_queue()

    provider = AsyncMock()
    provider.start.return_value = verification_decision()
    engine = make_engine(
        context, provider, ExecutionLimits(max_steps=1, max_recovery_actions=0)
    )
    outcome = await engine.run()
    assert outcome.reason == TerminationReason.VERIFICATION_PASSED
    assert not outcome.succeeded
    assert "Atomic final verification" in outcome.message
    assert outcome.stats.tool_calls == 1
    assert outcome.stats.recovery_attempts == 0

    provider.respond.assert_not_awaited()


@pytest.mark.asyncio
async def test_mixed_verification_batch_is_rejected(isolated_database):
    context = await prepare_context()
    provider = AsyncMock()
    provider.start.return_value = AgentDecision(
        tool_calls=(
            AgentToolCall("inspect_system", {}),
            AgentToolCall("request_verification", {"wait_seconds": 0}),
        ),
    )

    engine = make_engine(context, provider)
    outcome = await engine.run()
    assert outcome.reason == TerminationReason.PROTOCOL_ERROR
    assert outcome.stats.tool_calls == 0


@pytest.mark.asyncio
async def test_kill_switch_blocks_verification(isolated_database):
    context = await prepare_context()
    async with transaction() as session:
        await SystemStateRepository.set(session, "kill_switch", "true")
    result = await create_agent_registry().execute(
        "request_verification", {"wait_seconds": 0}, context
    )
    assert not result.success


@pytest.mark.asyncio
async def test_verification_rejects_wrong_incident_context(isolated_database):
    context = await prepare_context()
    invalid_context = ToolContext(run_id=context.run_id, incident_id="wrong-incident")
    result = await create_agent_registry().execute(
        "request_verification", {"wait_seconds": 0}, invalid_context
    )
    assert not result.success


@pytest.mark.asyncio
async def test_pending_verification_can_be_cancelled(isolated_database):
    context = await prepare_context()
    await enable_worker(context)

    provider = AsyncMock()
    provider.start.return_value = verification_decision(wait_seconds=30)
    engine = make_engine(context, provider)
    task = asyncio.create_task(engine.run())

    try:
        async with asyncio.timeout(5):
            while True:
                events = await get_events(run_id=context.run_id, limit=100)

                if any(
                    event["event_type"] == "verification_started" for event in events
                ):
                    break

                await asyncio.sleep(0.05)

        engine.request_stop()
        outcome = await asyncio.wait_for(task, timeout=5)
        assert outcome.reason == TerminationReason.CANCELLED
        assert not outcome.succeeded

        provider.respond.assert_not_awaited()

    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
