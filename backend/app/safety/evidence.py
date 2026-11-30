"""Run-scoped inspection evidence for recovery authorization."""

from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import AuditEvent
from app.safety.policy import MAX_JOB_ATTEMPTS, PolicyViolation
from app.tools.contracts import ToolContext

MAX_EVIDENCE_AGE_SECONDS = 60
TRUSTED_EVIDENCE_TOOLS = frozenset(
    {
        "inspect_worker",
        "inspect_queue",
        "inspect_order",
        "inspect_transaction",
    }
)


def is_fresh(timestamp: str) -> bool:
    """Reject expired, malformed, or future evidence."""
    try:
        observed_at = datetime.fromisoformat(timestamp)

        if observed_at.tzinfo is None:
            return False

        age = (datetime.now(timezone.utc) - observed_at).total_seconds()
        return 0 <= age <= MAX_EVIDENCE_AGE_SECONDS

    except (TypeError, ValueError):
        return False


async def get_inspection_evidence(
    session: AsyncSession, context: ToolContext
) -> list[dict]:
    """Load successful trusted inspections for this execution."""
    events = (
        await session.scalars(
            select(AuditEvent)
            .where(
                AuditEvent.run_id == context.run_id,
                AuditEvent.event_type == "agent_tool_completed",
            )
            .order_by(AuditEvent.id.desc())
        )
    ).all()

    evidence = []

    for event in events:
        payload = event.payload

        if not isinstance(payload, dict):
            continue

        if payload.get("incident_id") != context.incident_id:
            continue

        if not is_fresh(event.timestamp):
            continue

        tool = payload.get("tool")

        if tool not in TRUSTED_EVIDENCE_TOOLS:
            continue

        result = payload.get("result")

        if not isinstance(result, dict):
            continue

        if result.get("success") is not True or result.get("tool") != tool:
            continue

        data = result.get("data")

        if not isinstance(data, dict):
            continue

        evidence.append(
            {
                "event_id": event.id,
                "tool": tool,
                "step": payload.get("step"),
                "timestamp": event.timestamp,
                "data": data,
            }
        )

    return evidence


async def get_previous_recovery_events(
    session: AsyncSession, context: ToolContext
) -> list[AuditEvent]:
    """Load committed recovery history for this run."""
    return list(
        (
            await session.scalars(
                select(AuditEvent)
                .where(
                    AuditEvent.run_id == context.run_id,
                    AuditEvent.event_type == "recovery_applied",
                )
                .order_by(AuditEvent.id.desc())
            )
        ).all()
    )


def last_job_recovery_id(events: list[AuditEvent], job_id: str) -> int:
    """Find the latest mutation affecting a particular job."""
    for event in events:
        for change in event.payload.get("changes", []):
            if change.get("job_id") == job_id:
                return event.id

    return 0


def require_worker_evidence(
    evidence: list[dict], recovery_events: list[AuditEvent]
) -> int:
    """Require a recent observation of a disabled worker."""
    last_restart_id = max(
        (
            event.id
            for event in recovery_events
            if event.payload.get("action") == "restart_worker"
        ),
        default=0,
    )

    for item in evidence:
        if item["tool"] != "inspect_worker":
            continue

        if item["event_id"] <= last_restart_id:
            continue

        if item["data"].get("worker_enabled") is False:
            return item["event_id"]

        break

    raise PolicyViolation(
        "INSPECTION_REQUIRED", "Inspect the disabled worker before requesting recovery"
    )


def queue_observation(
    evidence: list[dict], job_id: str, after_event_id: int
) -> dict | None:
    """Find the newest eligible queue observation for a job."""
    for item in evidence:
        if item["tool"] != "inspect_queue":
            continue

        if item["event_id"] <= after_event_id:
            continue

        for job in item["data"].get("jobs", []):
            if job.get("job_id") == job_id:
                return {
                    "event_id": item["event_id"],
                    "job": job,
                }

    return None


def transaction_observation(
    evidence: list[dict], order_id: str, after_event_id: int
) -> dict | None:
    """Find recent committed transaction evidence."""
    for item in evidence:
        if item["tool"] != "inspect_transaction":
            continue

        if item["event_id"] <= after_event_id:
            continue

        data = item["data"]

        if data.get("order_id") == order_id:
            return item

    return None


def require_job_evidence(
    action: str, job_id: str, evidence: list[dict], recovery_events: list[AuditEvent]
) -> list[int]:
    """Require action-specific observations before mutation."""
    last_recovery_id = last_job_recovery_id(recovery_events, job_id)
    observation = queue_observation(evidence, job_id, last_recovery_id)

    if observation is None:
        raise PolicyViolation(
            "INSPECTION_REQUIRED", f"Inspect the current queue state for job {job_id}"
        )

    job = observation["job"]
    evidence_ids = [observation["event_id"]]

    if job.get("order_status") != "pending":
        raise PolicyViolation("INSPECTION_CONFLICT", "Observed order is not pending")

    status = job.get("job_status")
    attempts = job.get("attempts")

    if action == "release_stale_jobs":
        supported = (
            status == "processing"
            and job.get("lease_expired") is True
            and job.get("ledger_exists") is False
            and type(attempts) is int
            and 0 <= attempts < MAX_JOB_ATTEMPTS
        )

    elif action == "retry_jobs":
        supported = (
            status == "failed"
            and job.get("ledger_exists") is False
            and type(attempts) is int
            and 0 <= attempts < MAX_JOB_ATTEMPTS
        )

    elif action in {"reconcile_jobs", "quarantine_jobs"}:
        inactive = status in {"queued", "failed"} or (
            status == "processing" and job.get("lease_expired") is True
        )
        ledger = transaction_observation(
            evidence, job.get("order_id"), last_recovery_id
        )

        if ledger is None:
            raise PolicyViolation(
                "INSPECTION_REQUIRED",
                "Inspect the committed transaction before recovery",
            )

        data = ledger["data"]
        evidence_ids.append(ledger["event_id"])

        ledger_present = (
            job.get("ledger_exists") is True
            and data.get("order_found") is True
            and data.get("ledger_found") is True
            and data.get("transaction_id") == job.get("transaction_id")
        )

        if action == "reconcile_jobs":
            supported = (
                inactive
                and ledger_present
                and data.get("status") == "committed"
                and data.get("amount_matches") is True
                and data.get("idempotency_key_matches") is True
            )
        else:
            supported = (
                inactive
                and ledger_present
                and (
                    data.get("status") != "committed"
                    or data.get("amount_matches") is False
                    or data.get("idempotency_key_matches") is False
                )
            )

    else:
        supported = False

    if not supported:
        raise PolicyViolation(
            "INSPECTION_CONFLICT", f"Inspection evidence does not support {action}"
        )

    return evidence_ids


async def authorize_inspection_evidence(
    session: AsyncSession,
    context: ToolContext,
    action: str,
    job_ids: list[str] | None = None,
) -> list[int]:
    """Authorize recovery using recent trusted observations."""
    evidence = await get_inspection_evidence(session, context)
    recovery_events = await get_previous_recovery_events(session, context)

    if action == "restart_worker":
        return [require_worker_evidence(evidence, recovery_events)]

    if not job_ids:
        raise PolicyViolation(
            "INSPECTION_REQUIRED", "Recovery requires inspected job targets"
        )

    evidence_ids = set()

    for job_id in job_ids:
        evidence_ids.update(
            require_job_evidence(action, job_id, evidence, recovery_events)
        )

    return sorted(evidence_ids)
