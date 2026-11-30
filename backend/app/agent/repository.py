"""Persistent lifecycle management for autonomous agent runs."""

from sqlalchemy import select

from app.agent.runtime import ExecutionOutcome, TerminationReason
from app.database.audit import append_event
from app.database.models import AgentRun, Incident, generate_id, utc_now
from app.database.repositories import SystemStateRepository, serialize_model
from app.database.session import read_snapshot, transaction
from app.verifier.finalization import evaluate_finalization


class AgentRunConflictError(RuntimeError):
    """Raised when an agent run cannot safely transition."""


class IncidentNotFoundError(RuntimeError):
    """Raised when the requested incident does not exist."""


class AgentRunNotFoundError(RuntimeError):
    """Raised when the requested agent run does not exist."""


async def create_agent_run(incident_id: str) -> dict:
    """Atomically claim an incident and create its agent run."""
    async with transaction() as session:
        kill_switch = await SystemStateRepository.get(session, "kill_switch", "true")

        if kill_switch != "false":
            raise AgentRunConflictError(
                "Cannot start agent while kill switch is active"
            )

        incident = await session.get(Incident, incident_id)

        if incident is None:
            raise IncidentNotFoundError(f"Incident {incident_id} not found")

        if incident.status != "open":
            raise AgentRunConflictError(f"Incident is not open: {incident.status}")

        active_run = await session.scalar(
            select(AgentRun.id).where(AgentRun.status == "running").limit(1)
        )

        if active_run is not None:
            raise AgentRunConflictError("Another agent run is already active")

        run = AgentRun(
            id=generate_id(),
            incident_id=incident.id,
            status="running",
            step_count=0,
            recovery_count=0,
            started_at=utc_now(),
        )

        incident.status = "investigating"
        session.add(run)
        await session.flush()

        await append_event(
            session,
            event_type="agent_run_created",
            payload={
                "incident_id": incident.id,
                "run_id": run.id,
                "incident_status": incident.status,
                "run_status": run.status,
            },
            run_id=run.id,
        )

        return serialize_model(run)


async def get_agent_run(run_id: str) -> dict | None:
    """Retrieve a persisted agent run."""
    async with read_snapshot() as session:
        run = await session.get(AgentRun, run_id)

        if run is None:
            return None

        return serialize_model(run)


async def list_agent_runs(
    incident_id: str | None = None, limit: int = 100
) -> list[dict]:
    """Retrieve recent agent runs."""
    limit = max(1, min(limit, 1000))

    async with read_snapshot() as session:
        statement = select(AgentRun)

        if incident_id is not None:
            statement = statement.where(AgentRun.incident_id == incident_id)

        statement = statement.order_by(AgentRun.started_at.desc()).limit(limit)
        result = await session.scalars(statement)

        return [serialize_model(run) for run in result.all()]


async def get_active_agent_run() -> dict | None:
    """Retrieve the currently active agent run."""
    async with read_snapshot() as session:
        run = await session.scalar(
            select(AgentRun)
            .where(AgentRun.status == "running")
            .order_by(AgentRun.started_at.desc())
            .limit(1)
        )

        if run is None:
            return None

        return serialize_model(run)


async def update_run_progress(run_id: str, step_count: int) -> dict:
    """Persist monotonic execution progress."""
    if step_count < 0:
        raise ValueError("Step count cannot be negative")

    async with transaction() as session:
        run = await session.get(AgentRun, run_id)

        if run is None:
            raise AgentRunNotFoundError(f"Agent run {run_id} not found")

        if run.status != "running":
            raise AgentRunConflictError("Cannot update a terminated agent run")

        if step_count < run.step_count:
            raise AgentRunConflictError("Execution progress cannot move backwards")

        run.step_count = step_count
        await session.flush()
        return serialize_model(run)


def terminal_statuses(reason: TerminationReason) -> tuple[str, str]:
    """Map an execution outcome to safe persistent states."""
    if reason in {
        TerminationReason.VERIFIED_SUCCESS,
        TerminationReason.VERIFICATION_PASSED,
    }:
        raise AgentRunConflictError(
            "Verified success requires independent verification"
        )

    if reason in {TerminationReason.KILL_SWITCH, TerminationReason.CANCELLED}:
        return "stopped", "aborted"

    if reason == TerminationReason.TIMEOUT:
        return "timed_out", "escalated"

    if reason in {
        TerminationReason.VERIFICATION_REQUIRED,
        TerminationReason.ESCALATED,
        TerminationReason.STEP_BUDGET_EXHAUSTED,
        TerminationReason.RECOVERY_BUDGET_EXHAUSTED,
    }:
        return "escalated", "escalated"

    return "failed", "escalated"


async def finalize_agent_run(run_id: str, outcome: ExecutionOutcome) -> dict:
    """Persist terminal status with atomic independent verification."""
    from dataclasses import asdict

    if outcome.reason == TerminationReason.VERIFIED_SUCCESS:
        raise AgentRunConflictError(
            "Verified success requires independent verification"
        )

    async with transaction() as session:
        run = await session.get(AgentRun, run_id)

        if run is None:
            raise AgentRunNotFoundError(f"Agent run {run_id} not found")

        if run.status != "running":
            raise AgentRunConflictError("Agent run has already terminated")

        incident = await session.get(Incident, run.incident_id)

        if incident is None:
            raise IncidentNotFoundError("Associated incident not found")

        if incident.status != "investigating":
            raise AgentRunConflictError("Incident is not under investigation")

        reason = outcome.reason
        message = outcome.message
        verified_success = False
        run.step_count = max(run.step_count, outcome.stats.tool_calls)
        await session.flush()

        kill_switch = await SystemStateRepository.get(session, "kill_switch", "true")

        if kill_switch != "false":
            reason = TerminationReason.KILL_SWITCH
            message = "Emergency stop prevents successful finalization."

        elif reason == TerminationReason.VERIFICATION_PASSED:
            decision = await evaluate_finalization(session, run, incident)
            reason = decision.reason
            message = decision.message
            verified_success = decision.verified

            await append_event(
                session,
                event_type="final_verification_completed",
                payload={
                    "incident_id": incident.id,
                    "run_id": run.id,
                    "passed": verified_success,
                    "termination_reason": reason.value,
                    "message": message,
                    "report": (
                        decision.report.to_dict()
                        if decision.report is not None
                        else None
                    ),
                },
                run_id=run.id,
            )

        if verified_success:
            run_status = "succeeded"
            incident_status = "resolved"
            await SystemStateRepository.set(session, "fault_mode", "none")

        else:
            run_status, incident_status = terminal_statuses(reason)

        finished_at = utc_now()
        run.status = run_status
        run.finished_at = finished_at
        incident.status = incident_status

        if verified_success:
            incident.resolved_at = finished_at

        await append_event(
            session,
            event_type="agent_run_finalized",
            payload={
                "incident_id": incident.id,
                "run_status": run_status,
                "incident_status": incident_status,
                "termination_reason": reason.value,
                "message": message,
                "stats": asdict(outcome.stats),
                "elapsed_seconds": outcome.elapsed_seconds,
                "committed_recovery_actions": run.recovery_count,
                "verified_success": verified_success,
            },
            run_id=run.id,
        )

        await session.flush()
        return serialize_model(run)


async def reconcile_orphaned_runs() -> list[dict]:
    """Safely terminate abandoned runs during application startup."""
    reconciled = []

    async with transaction() as session:
        result = await session.scalars(
            select(AgentRun).where(AgentRun.status == "running")
        )

        for run in result.all():
            incident = await session.get(Incident, run.incident_id)
            run.status = "failed"
            run.finished_at = utc_now()

            if incident is not None and incident.status == "investigating":
                incident.status = "escalated"

            incident_status = incident.status if incident is not None else None

            await append_event(
                session,
                event_type="agent_run_finalized",
                payload={
                    "incident_id": run.incident_id,
                    "run_status": run.status,
                    "incident_status": incident_status,
                    "termination_reason": (TerminationReason.ORPHANED_RUN.value),
                    "message": (
                        "Previous execution was interrupted "
                        "before a terminal outcome was persisted"
                    ),
                    "stats": None,
                    "elapsed_seconds": None,
                    "committed_recovery_actions": (run.recovery_count),
                    "verified_success": False,
                },
                run_id=run.id,
            )

            await append_event(
                session,
                event_type="orphaned_run_reconciled",
                payload={
                    "incident_id": run.incident_id,
                    "run_id": run.id,
                    "preserved_step_count": run.step_count,
                    "preserved_recovery_count": (run.recovery_count),
                    "automatic_resume": False,
                },
                run_id=run.id,
            )

            reconciled.append(serialize_model(run))

        await session.flush()

    return reconciled
