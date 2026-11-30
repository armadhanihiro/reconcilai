"""Persistent emergency stop and operator-controlled reset."""

import asyncio

from app.agent.manager import agent_manager
from app.agent.repository import get_active_agent_run
from app.database.audit import append_event
from app.database.repositories import SystemStateRepository
from app.database.session import read_snapshot, transaction
from app.environment.worker import worker


class EmergencyConflictError(RuntimeError):
    """Emergency state cannot safely transition."""


class EmergencyController:
    """Coordinate emergency state and runtime cancellation."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()

    async def status(self) -> dict:
        async with read_snapshot() as session:
            state = await SystemStateRepository.get_all(session)

        active_run = await get_active_agent_run()

        return {
            "kill_switch": state.get("kill_switch") != "false",
            "worker_enabled": state.get("worker_enabled") == "true",
            "worker_running": worker.is_running,
            "agent_running": agent_manager.is_running,
            "active_run_id": (active_run["id"] if active_run is not None else None),
            "manual_reset_required": (state.get("kill_switch") != "false"),
        }

    async def activate(self, reason: str) -> dict:
        """Persist emergency state and cancel active operations."""
        async with self._lock:
            async with transaction() as session:
                previous = await SystemStateRepository.get(
                    session, "kill_switch", "true"
                )
                await SystemStateRepository.set(session, "kill_switch", "true")
                await SystemStateRepository.set(session, "worker_enabled", "false")
                await append_event(
                    session,
                    event_type="kill_switch_activated",
                    payload={
                        "reason": reason,
                        "source": "human_operator",
                        "previously_active": previous != "false",
                        "kill_switch": True,
                        "worker_enabled": False,
                    },
                )

            run_id = await agent_manager.emergency_stop()

            # Cancellation signals are delivered before waiting
            # for background cleanup.
            await worker.stop()
            await self._record_dispatch(run_id)

            return {
                **await self.status(),
                "stop_requested": True,
                "interrupted_run_id": run_id,
            }

    async def _record_dispatch(self, run_id: str | None) -> None:
        async with transaction() as session:
            await append_event(
                session,
                event_type="emergency_stop_dispatched",
                payload={
                    "interrupted_run_id": run_id,
                    "worker_running": worker.is_running,
                    "agent_running": agent_manager.is_running,
                },
                run_id=run_id,
            )

    async def reset(self, reason: str) -> dict:
        """Clear emergency latch without resuming an old execution."""
        async with self._lock:
            if (
                agent_manager.is_running
                or worker.is_running
                or await get_active_agent_run() is not None
            ):
                raise EmergencyConflictError(
                    "Wait for active execution to terminate before reset"
                )

            async with transaction() as session:
                current = await SystemStateRepository.get(
                    session, "kill_switch", "true"
                )

                if current == "false":
                    raise EmergencyConflictError("Emergency kill switch is not active")

                await SystemStateRepository.set(session, "kill_switch", "false")

                # Remain paused after emergency reset.
                await SystemStateRepository.set(session, "worker_enabled", "false")
                await append_event(
                    session,
                    event_type="kill_switch_reset",
                    payload={
                        "reason": reason,
                        "source": "human_operator",
                        "kill_switch": False,
                        "worker_enabled": False,
                        "automatic_agent_resume": False,
                    },
                )

            # Restore the worker runtime, but keep processing
            # disabled until explicitly authorized.
            await worker.start()
            return await self.status()


emergency_controller = EmergencyController()
