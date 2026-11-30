"""Background lifecycle orchestration for autonomous agent runs."""

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass, replace

from app.agent.engine import AutonomousAgentEngine
from app.agent.gemini import GeminiProvider
from app.agent.repository import (
    AgentRunConflictError,
    create_agent_run,
    finalize_agent_run,
    get_agent_run,
    reconcile_orphaned_runs,
)
from app.agent.runtime import ExecutionOutcome, ExecutionStats, TerminationReason
from app.database.audit import record_event
from app.tools.contracts import ToolContext
from app.tools.factory import create_agent_registry

logger = logging.getLogger(__name__)

EngineFactory = Callable[[ToolContext], AutonomousAgentEngine]


def build_engine(context: ToolContext) -> AutonomousAgentEngine:
    """Construct an isolated agent engine for one run."""
    registry = create_agent_registry()

    async def on_provider_event(event_type: str, payload: dict) -> None:
        await record_event(
            event_type=event_type,
            payload={
                **payload,
                "incident_id": context.incident_id,
            },
            run_id=context.run_id,
        )

    provider = GeminiProvider(registry, on_event=on_provider_event)
    return AutonomousAgentEngine(provider=provider, registry=registry, context=context)


@dataclass(slots=True)
class ActiveExecution:
    """In-memory ownership of a persisted agent run."""

    run_id: str
    incident_id: str
    engine: AutonomousAgentEngine
    task: asyncio.Task


class AgentRunManager:
    """Coordinate persistent runs and background execution."""

    def __init__(self, engine_factory: EngineFactory = build_engine) -> None:
        self._engine_factory = engine_factory
        self._active: ActiveExecution | None = None
        self._lock = asyncio.Lock()
        self._closing = False

    @property
    def is_running(self) -> bool:
        return self._active is not None and not self._active.task.done()

    @property
    def active_run_id(self) -> str | None:
        if not self.is_running:
            return None

        if self._active is None:
            return None

        return self._active.run_id

    async def startup(self) -> None:
        """Prepare manager and reconcile abandoned executions."""
        async with self._lock:
            if self.is_running:
                raise AgentRunConflictError(
                    "Cannot initialize while an agent is running"
                )

            reconciled = await reconcile_orphaned_runs()

            if reconciled:
                logger.warning("Reconciled %d orphaned agent run(s)", len(reconciled))

            self._active = None
            self._closing = False

    async def start_run(self, incident_id: str) -> dict:
        """Claim an incident and launch its background agent."""
        async with self._lock:
            if self._closing:
                raise AgentRunConflictError("Agent manager is shutting down")

            if self.is_running:
                raise AgentRunConflictError("An agent execution is already active")

            run = await create_agent_run(incident_id)
            run_id = run["id"]
            context = ToolContext(run_id=run_id, incident_id=incident_id)

            try:
                engine = self._engine_factory(context)

            except Exception as exc:
                logger.exception("Agent initialization failed")

                await finalize_agent_run(
                    run_id,
                    ExecutionOutcome(
                        reason=TerminationReason.PROVIDER_ERROR,
                        message=(f"Agent initialization failed: {type(exc).__name__}"),
                        stats=ExecutionStats(),
                        elapsed_seconds=0,
                    ),
                )

                raise AgentRunConflictError(
                    "Unable to initialize agent provider"
                ) from exc

            task = asyncio.create_task(
                self._execute(run_id, engine), name=f"agent-run-{run_id}"
            )
            self._active = ActiveExecution(
                run_id=run_id, incident_id=incident_id, engine=engine, task=task
            )
            return run

    async def _execute(self, run_id: str, engine: AutonomousAgentEngine) -> None:
        """Execute an agent and persist its terminal outcome."""
        try:
            outcome = await engine.run()

        except asyncio.CancelledError:
            outcome = ExecutionOutcome(
                reason=TerminationReason.CANCELLED,
                message="Background execution cancelled",
                stats=engine.budget.stats,
                elapsed_seconds=engine.budget.elapsed_seconds,
            )

        except Exception as exc:
            logger.exception("Unhandled agent execution failure")
            outcome = ExecutionOutcome(
                reason=TerminationReason.INTERNAL_ERROR,
                message=(f"Unhandled execution failure: {type(exc).__name__}"),
                stats=engine.budget.stats,
                elapsed_seconds=engine.budget.elapsed_seconds,
            )

        try:
            async with self._lock:
                if (
                    isinstance(engine, AutonomousAgentEngine)
                    and engine.guard.stop_requested
                ):
                    outcome = replace(
                        outcome,
                        reason=engine.guard.stop_reason,
                        message="Execution stopped before finalization.",
                    )

                await finalize_agent_run(run_id, outcome)

        except Exception:
            logger.exception("Failed to persist terminal state for run %s", run_id)
            raise

    async def emergency_stop(self) -> str | None:
        """Immediately signal cancellation of an active execution."""
        async with self._lock:
            active = self._active

            if active is None or active.task.done():
                return None

            active.engine.request_stop(TerminationReason.KILL_SWITCH)
            return active.run_id

    async def stop_run(self, run_id: str) -> dict:
        """Signal cooperative cancellation for an owned run."""
        async with self._lock:
            active = self._active

            if active is None or active.run_id != run_id or active.task.done():
                raise AgentRunConflictError("Requested run is not actively executing")

            active.engine.request_stop()

        return {
            "run_id": run_id,
            "stop_requested": True,
        }

    async def wait_for_run(self, run_id: str, timeout: float = 130) -> dict | None:
        """Wait for an owned run without cancelling on timeout."""
        async with self._lock:
            active = self._active

            if active is not None and active.run_id == run_id:
                task = active.task
            else:
                task = None

        if task is not None:
            await asyncio.wait_for(asyncio.shield(task), timeout=timeout)

        return await get_agent_run(run_id)

    async def shutdown(self) -> None:
        """Stop active execution before application shutdown."""
        async with self._lock:
            self._closing = True
            active = self._active

            if active is None:
                return

            if not active.task.done():
                active.engine.request_stop()

        try:
            await asyncio.wait_for(asyncio.shield(active.task), timeout=10)

        except TimeoutError:
            logger.warning("Agent shutdown exceeded grace period")
            active.task.cancel()
            await asyncio.gather(active.task, return_exceptions=True)

        finally:
            async with self._lock:
                self._active = None


agent_manager = AgentRunManager()
