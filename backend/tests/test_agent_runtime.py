"""Tests for deterministic agent execution constraints."""

import asyncio

import pytest

from app.agent.guard import ExecutionGuard
from app.agent.runtime import (
    ExecutionBudget,
    ExecutionHalted,
    ExecutionLimits,
    ExecutionOutcome,
    ExecutionStats,
    TerminationReason,
)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"max_steps": 0},
        {"max_recovery_actions": -1},
        {"timeout_seconds": 0},
    ],
)
def test_invalid_execution_limits(kwargs):
    with pytest.raises(ValueError):
        ExecutionLimits(**kwargs)


def test_tool_budget_is_enforced():
    budget = ExecutionBudget(ExecutionLimits(max_steps=2))
    budget.reserve_tool_call()
    budget.reserve_tool_call()

    with pytest.raises(ExecutionHalted) as exc:
        budget.reserve_tool_call()

    assert exc.value.reason == TerminationReason.STEP_BUDGET_EXHAUSTED
    assert budget.stats.tool_calls == 2


def test_failed_recovery_consumes_budget():
    budget = ExecutionBudget(ExecutionLimits(max_recovery_actions=1))
    budget.reserve_tool_call(recovery=True)
    budget.record_tool_result(success=False, recovery=True)

    assert budget.remaining_recoveries == 0
    assert budget.stats.recovery_attempts == 1
    assert budget.stats.successful_recoveries == 0
    assert budget.stats.failed_tools == 1

    with pytest.raises(ExecutionHalted) as exc:
        budget.reserve_tool_call(recovery=True)

    assert exc.value.reason == TerminationReason.RECOVERY_BUDGET_EXHAUSTED


def test_inspection_allowed_without_recovery_budget():
    budget = ExecutionBudget(ExecutionLimits(max_recovery_actions=0))
    budget.reserve_tool_call()

    assert budget.stats.tool_calls == 1
    assert budget.stats.recovery_attempts == 0


def test_successful_recovery_statistics():
    budget = ExecutionBudget(ExecutionLimits())
    budget.reserve_tool_call(recovery=True)
    budget.record_tool_result(success=True, recovery=True)

    assert budget.stats.successful_tools == 1
    assert budget.stats.successful_recoveries == 1


def test_expired_deadline():
    budget = ExecutionBudget(ExecutionLimits())
    budget.started_at -= 121

    with pytest.raises(ExecutionHalted) as exc:
        budget.check_deadline()

    assert exc.value.reason == TerminationReason.TIMEOUT


def test_unverified_outcome_is_not_success():
    outcome = ExecutionOutcome(
        reason=TerminationReason.VERIFICATION_REQUIRED,
        message="Recovery requires verification",
        stats=ExecutionStats(),
        elapsed_seconds=1.0,
    )
    assert not outcome.succeeded


def test_verified_outcome_is_success():
    outcome = ExecutionOutcome(
        reason=TerminationReason.VERIFIED_SUCCESS,
        message="Independent verification passed",
        stats=ExecutionStats(),
        elapsed_seconds=1.0,
    )
    assert outcome.succeeded


@pytest.mark.asyncio
async def test_bounded_operation_returns_result():
    guard = ExecutionGuard(ExecutionBudget(ExecutionLimits()))
    result = await guard.run_bounded(asyncio.sleep(0, result="completed"))
    assert result == "completed"


@pytest.mark.asyncio
async def test_bounded_operation_timeout():
    guard = ExecutionGuard(ExecutionBudget(ExecutionLimits(timeout_seconds=0.05)))
    cancelled = asyncio.Event()

    async def operation():
        try:
            await asyncio.sleep(10)
        finally:
            cancelled.set()

    with pytest.raises(ExecutionHalted) as exc:
        await guard.run_bounded(operation())

    assert exc.value.reason == TerminationReason.TIMEOUT
    assert cancelled.is_set()


@pytest.mark.asyncio
async def test_active_operation_cancellation():
    guard = ExecutionGuard(ExecutionBudget(ExecutionLimits()))
    started = asyncio.Event()
    cancelled = asyncio.Event()

    async def operation():
        try:
            started.set()
            await asyncio.sleep(10)
        finally:
            cancelled.set()

    task = asyncio.create_task(guard.run_bounded(operation()))
    await asyncio.wait_for(started.wait(), timeout=1)
    guard.request_stop()

    with pytest.raises(ExecutionHalted) as exc:
        await asyncio.wait_for(task, timeout=1)

    assert exc.value.reason == TerminationReason.CANCELLED
    assert cancelled.is_set()


@pytest.mark.asyncio
async def test_checkpoint_rejects_active_kill_switch(isolated_database):
    from app.database.repositories import SystemStateRepository
    from app.database.session import transaction

    async with transaction() as session:
        await SystemStateRepository.set(session, "kill_switch", "true")

    guard = ExecutionGuard(ExecutionBudget(ExecutionLimits()))

    with pytest.raises(ExecutionHalted) as exc:
        await guard.checkpoint()

    assert exc.value.reason == TerminationReason.KILL_SWITCH


@pytest.mark.asyncio
async def test_checkpoint_allows_healthy_state(isolated_database):
    guard = ExecutionGuard(ExecutionBudget(ExecutionLimits()))
    await guard.checkpoint()
