"""Atomic verification and final recovery authorization."""

from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.runtime import TerminationReason
from app.config import settings
from app.database.models import AgentRun, AuditEvent, Incident
from app.database.repositories import SystemStateRepository
from app.verifier.contracts import VerificationReport
from app.verifier.engine import VerificationError, verify_in_session


@dataclass(frozen=True, slots=True)
class FinalizationDecision:
    reason: TerminationReason
    message: str
    report: VerificationReport | None = None

    @property
    def verified(self) -> bool:
        return (
            self.reason == TerminationReason.VERIFIED_SUCCESS
            and self.report is not None
            and self.report.passed
        )


async def has_passed_verification_evidence(
    session: AsyncSession, run: AgentRun
) -> bool:
    """Require a genuine prior verification audit for this run."""
    event = await session.scalar(
        select(AuditEvent)
        .where(
            AuditEvent.run_id == run.id,
            AuditEvent.event_type == "verification_completed",
        )
        .order_by(AuditEvent.id.desc())
        .limit(1)
    )

    if event is None:
        return False

    payload = event.payload

    if not isinstance(payload, dict):
        return False

    return (
        payload.get("run_id") == run.id
        and payload.get("incident_id") == run.incident_id
        and payload.get("passed") is True
        and payload.get("passed_checks") == 6
        and payload.get("failed_checks") == 0
        and payload.get("total_checks") == 6
    )


def deadline_expired(run: AgentRun) -> bool:
    elapsed = (
        datetime.now(timezone.utc) - datetime.fromisoformat(run.started_at)
    ).total_seconds()
    return elapsed >= settings.agent_timeout_seconds


async def evaluate_finalization(
    session: AsyncSession, run: AgentRun, incident: Incident
) -> FinalizationDecision:
    """Recompute recovery evidence inside the final write transaction."""
    if (
        run.status != "running"
        or incident.status != "investigating"
        or run.incident_id != incident.id
    ):
        return FinalizationDecision(
            reason=TerminationReason.ESCALATED,
            message="Final verification requires an active investigation.",
        )

    kill_switch = await SystemStateRepository.get(session, "kill_switch", "true")

    if kill_switch != "false":
        return FinalizationDecision(
            reason=TerminationReason.KILL_SWITCH,
            message="Emergency stop prevents verified finalization.",
        )

    if deadline_expired(run):
        return FinalizationDecision(
            reason=TerminationReason.TIMEOUT,
            message="Execution deadline expired before final verification.",
        )

    if not await has_passed_verification_evidence(session, run):
        return FinalizationDecision(
            reason=TerminationReason.ESCALATED,
            message="No valid independent verification evidence exists.",
        )

    try:
        report = await verify_in_session(session, run.id)

    except VerificationError:
        return FinalizationDecision(
            reason=TerminationReason.ESCALATED,
            message="Independent final verification could not be established.",
        )

    if deadline_expired(run):
        return FinalizationDecision(
            reason=TerminationReason.TIMEOUT,
            message="Execution deadline expired during final verification.",
            report=report,
        )

    if not report.passed:
        return FinalizationDecision(
            reason=TerminationReason.ESCALATED,
            message="Business invariants failed during atomic final verification.",
            report=report,
        )

    return FinalizationDecision(
        reason=TerminationReason.VERIFIED_SUCCESS,
        message="All six business invariants independently verified.",
        report=report,
    )
