"""Tests for atomic independently verified recovery finalization."""

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from app.agent.contracts import AgentDecision, AgentToolCall
from app.agent.engine import AutonomousAgentEngine
from app.agent.repository import (
    AgentRunConflictError,
    create_agent_run,
    finalize_agent_run,
    get_agent_run,
)
from app.agent.runtime import ExecutionOutcome, ExecutionStats, TerminationReason
from app.config import settings
from app.database.audit import get_events
from app.database.models import AgentRun, Incident, Order
from app.database.repositories import SystemStateRepository
from app.database.session import read_snapshot, transaction
from app.environment.worker import worker
from app.scenarios.definitions import ScenarioType
from app.scenarios.simulator import inject_incident
from app.tools.contracts import RecoveryArguments, ToolContext
from app.tools.factory import create_agent_registry
from app.tools.recovery import restart_worker
from tests.test_recovery import collect_inspection


async def prepare_context():
    incident = await inject_incident(ScenarioType.DEAD_WORKER, order_count=3)
    run = await create_agent_run(incident["incident_id"])

    return ToolContext(run_id=run["id"], incident_id=incident["incident_id"])


async def recover_orders(context):
    await collect_inspection(context, "inspect_worker")
    await restart_worker(
        RecoveryArguments(reason="Restore disabled transaction processing."), context
    )

    for _ in range(3):
        await worker.run_once()


async def obtain_verification(context):
    result = await create_agent_registry().execute(
        "request_verification", {"wait_seconds": 0}, context
    )
    assert result.success
    assert result.data["passed"] is True

    return result


def make_outcome(reason=TerminationReason.VERIFICATION_PASSED):
    return ExecutionOutcome(
        reason=reason,
        message="Recovery execution completed.",
        stats=ExecutionStats(),
        elapsed_seconds=1.0,
    )


async def get_incident(incident_id):
    async with read_snapshot() as session:
        incident = await session.get(Incident, incident_id)

        return {
            "status": incident.status,
            "resolved_at": incident.resolved_at,
        }


async def get_final_event(run_id):
    events = await get_events(run_id=run_id, limit=100)
    return next(
        event
        for event in reversed(events)
        if event["event_type"] == "agent_run_finalized"
    )


@pytest.mark.asyncio
async def test_verified_recovery_resolves_incident(isolated_database):
    context = await prepare_context()
    await recover_orders(context)
    await obtain_verification(context)

    run = await finalize_agent_run(context.run_id, make_outcome())
    incident = await get_incident(context.incident_id)
    assert run["status"] == "succeeded"
    assert run["finished_at"] is not None
    assert run["recovery_count"] == 1
    assert incident["status"] == "resolved"
    assert incident["resolved_at"] == run["finished_at"]

    event = await get_final_event(context.run_id)
    assert event["payload"]["verified_success"] is True
    assert event["payload"]["termination_reason"] == "verified_success"

    async with read_snapshot() as session:
        fault_mode = await SystemStateRepository.get(session, "fault_mode")

    assert fault_mode == "none"


@pytest.mark.asyncio
async def test_success_requires_prior_verification_evidence(isolated_database):
    context = await prepare_context()
    await recover_orders(context)

    run = await finalize_agent_run(context.run_id, make_outcome())
    assert run["status"] == "escalated"

    event = await get_final_event(context.run_id)
    assert event["payload"]["verified_success"] is False


@pytest.mark.asyncio
async def test_model_text_cannot_authorize_success(isolated_database):
    context = await prepare_context()
    await recover_orders(context)

    outcome = ExecutionOutcome(
        reason=TerminationReason.VERIFICATION_REQUIRED,
        message="All transactions recovered successfully.",
        stats=ExecutionStats(),
        elapsed_seconds=1.0,
    )
    run = await finalize_agent_run(context.run_id, outcome)
    assert run["status"] == "escalated"


@pytest.mark.asyncio
async def test_direct_verified_success_claim_rejected(isolated_database):
    context = await prepare_context()
    with pytest.raises(
        AgentRunConflictError, match="requires independent verification"
    ):
        await finalize_agent_run(
            context.run_id, make_outcome(TerminationReason.VERIFIED_SUCCESS)
        )

    run = await get_agent_run(context.run_id)
    assert run["status"] == "running"


@pytest.mark.asyncio
async def test_stale_verification_evidence_cannot_pass(isolated_database):
    context = await prepare_context()
    await recover_orders(context)
    await obtain_verification(context)

    async with transaction() as session:
        order = await session.scalar(select(Order).limit(1))
        order.amount_cents += 100

    run = await finalize_agent_run(context.run_id, make_outcome())
    assert run["status"] == "escalated"

    incident = await get_incident(context.incident_id)
    assert incident["status"] == "escalated"
    assert incident["resolved_at"] is None

    events = await get_events(run_id=context.run_id, limit=100)
    final_verification = next(
        event
        for event in events
        if event["event_type"] == "final_verification_completed"
    )
    assert final_verification["payload"]["passed"] is False
    assert final_verification["payload"]["report"]["passed"] is False


@pytest.mark.asyncio
async def test_kill_switch_wins_over_passed_verification(isolated_database):
    context = await prepare_context()
    await recover_orders(context)
    await obtain_verification(context)

    async with transaction() as session:
        await SystemStateRepository.set(session, "kill_switch", "true")

    run = await finalize_agent_run(context.run_id, make_outcome())
    assert run["status"] == "stopped"

    incident = await get_incident(context.incident_id)
    assert incident["status"] == "aborted"
    assert incident["resolved_at"] is None


@pytest.mark.asyncio
async def test_expired_deadline_prevents_final_success(isolated_database):
    context = await prepare_context()
    await recover_orders(context)
    await obtain_verification(context)

    async with transaction() as session:
        run = await session.get(AgentRun, context.run_id)
        run.started_at = (
            datetime.now(timezone.utc)
            - timedelta(seconds=settings.agent_timeout_seconds + 10)
        ).isoformat()

    result = await finalize_agent_run(context.run_id, make_outcome())
    assert result["status"] == "timed_out"


@pytest.mark.asyncio
async def test_finalization_cannot_execute_twice(isolated_database):
    context = await prepare_context()
    await recover_orders(context)
    await obtain_verification(context)
    await finalize_agent_run(context.run_id, make_outcome())

    with pytest.raises(AgentRunConflictError, match="already terminated"):
        await finalize_agent_run(context.run_id, make_outcome())


@pytest.mark.asyncio
async def test_finalization_rolls_back_on_audit_failure(isolated_database, monkeypatch):
    context = await prepare_context()
    await recover_orders(context)
    await obtain_verification(context)

    from app.agent import repository

    original_append_event = repository.append_event

    async def failing_append_event(session, event_type, payload, run_id=None):
        if event_type == "agent_run_finalized":
            raise RuntimeError("Simulated audit persistence failure")

        return await original_append_event(session, event_type, payload, run_id=run_id)

    monkeypatch.setattr(repository, "append_event", failing_append_event)

    with pytest.raises(RuntimeError, match="Simulated audit persistence failure"):
        await finalize_agent_run(context.run_id, make_outcome())

    run = await get_agent_run(context.run_id)
    incident = await get_incident(context.incident_id)
    assert run["status"] == "running"
    assert run["finished_at"] is None
    assert incident["status"] == "investigating"
    assert incident["resolved_at"] is None

    events = await get_events(run_id=context.run_id, limit=100)
    assert not any(
        event["event_type"] == "final_verification_completed" for event in events
    )
    async with read_snapshot() as session:
        fault_mode = await SystemStateRepository.get(session, "fault_mode")

    assert fault_mode == "dead_worker"


@pytest.mark.asyncio
async def test_engine_to_atomic_verified_finalization(isolated_database):
    context = await prepare_context()
    provider = AsyncMock()

    provider.start.return_value = AgentDecision(
        tool_calls=(AgentToolCall(name="inspect_worker", arguments={}),)
    )

    async def respond(results):
        result = results[0]
        assert result.success

        if result.tool == "inspect_worker":
            assert result.data["worker_enabled"] is False

            return AgentDecision(
                tool_calls=(
                    AgentToolCall(
                        name="restart_worker",
                        arguments={
                            "reason": ("Restore disabled transaction processing.")
                        },
                    ),
                )
            )

        assert result.tool == "restart_worker"

        for _ in range(3):
            await worker.run_once()

        return AgentDecision(
            tool_calls=(
                AgentToolCall(
                    name="request_verification", arguments={"wait_seconds": 0}
                ),
            )
        )

    provider.respond.side_effect = respond
    engine = AutonomousAgentEngine(
        provider=provider, registry=create_agent_registry(), context=context
    )
    outcome = await engine.run()
    assert outcome.reason == TerminationReason.VERIFICATION_PASSED
    assert not outcome.succeeded
    assert outcome.stats.tool_calls == 3
    assert outcome.stats.recovery_attempts == 1

    run = await finalize_agent_run(context.run_id, outcome)
    assert run["status"] == "succeeded"

    event = await get_final_event(context.run_id)
    assert event["payload"]["verified_success"] is True
