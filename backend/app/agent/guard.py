"""Deterministic execution guard for autonomous agents."""

import asyncio
from collections.abc import Awaitable
from typing import TypeVar

from app.agent.runtime import ExecutionBudget, ExecutionHalted, TerminationReason
from app.database.repositories import SystemStateRepository
from app.database.session import read_snapshot

T = TypeVar("T")


class ExecutionGuard:
    """Enforce runtime deadlines and emergency stop checks."""

    def __init__(self, budget: ExecutionBudget) -> None:
        self.budget = budget
        self._stop_requested = asyncio.Event()
        self._stop_reason = TerminationReason.CANCELLED

    @property
    def stop_requested(self) -> bool:
        return self._stop_requested.is_set()

    def request_stop(
        self, reason: TerminationReason = TerminationReason.CANCELLED
    ) -> None:
        """Request cancellation with an explicit termination reason."""
        if reason not in {TerminationReason.CANCELLED, TerminationReason.KILL_SWITCH}:
            raise ValueError("Invalid stop reason")

        if not self.stop_requested or reason == TerminationReason.KILL_SWITCH:
            self._stop_reason = reason

        self._stop_requested.set()

    @property
    def stop_reason(self) -> TerminationReason:
        return self._stop_reason

    async def checkpoint(self) -> None:
        """Verify execution is still authorized."""
        if self.stop_requested:
            raise ExecutionHalted(self._stop_reason, "Agent cancellation requested")

        self.budget.check_deadline()

        async with read_snapshot() as session:
            kill_switch = await SystemStateRepository.get(
                session, "kill_switch", default="true"
            )

        if kill_switch != "false":
            raise ExecutionHalted(
                TerminationReason.KILL_SWITCH, "Emergency kill switch is active"
            )

        self.budget.check_deadline()

    async def run_bounded(self, operation: Awaitable[T]) -> T:
        """Execute an operation within the remaining deadline."""
        task = asyncio.ensure_future(operation)
        stop_task = asyncio.create_task(self._stop_requested.wait())

        try:
            self.budget.check_deadline()

            if self.stop_requested:
                raise ExecutionHalted(self._stop_reason, "Agent cancellation requested")

            done, _ = await asyncio.wait(
                {task, stop_task},
                timeout=self.budget.remaining_seconds,
                return_when=asyncio.FIRST_COMPLETED,
            )

            if stop_task in done:
                raise ExecutionHalted(
                    TerminationReason.CANCELLED, "Agent operation cancelled"
                )

            if task not in done:
                raise ExecutionHalted(
                    TerminationReason.TIMEOUT, "Agent operation exceeded deadline"
                )

            return task.result()

        finally:
            for pending_task in (task, stop_task):
                if not pending_task.done():
                    pending_task.cancel()

            await asyncio.gather(task, stop_task, return_exceptions=True)
