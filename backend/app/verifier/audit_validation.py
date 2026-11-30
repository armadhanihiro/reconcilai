"""Historical validation of committed recovery evidence."""

from datetime import datetime

from app.database.models import AuditEvent
from app.safety.evidence import (
    MAX_EVIDENCE_AGE_SECONDS,
    TRUSTED_EVIDENCE_TOOLS,
    queue_observation,
    require_job_evidence,
    require_worker_evidence,
)
from app.safety.policy import (
    ALLOWED_RECOVERY_ACTIONS,
    PolicyViolation,
)

EXPECTED_TRANSITIONS = {
    "release_stale_jobs": ("queued", "pending", False),
    "retry_jobs": ("queued", "pending", False),
    "reconcile_jobs": ("completed", "completed", True),
    "quarantine_jobs": ("quarantined", "quarantined", True),
}


def historical_age(observed_at: str, recovered_at: str) -> float | None:
    try:
        observed = datetime.fromisoformat(observed_at)
        recovered = datetime.fromisoformat(recovered_at)

        if observed.tzinfo is None or recovered.tzinfo is None:
            return None

        return (recovered - observed).total_seconds()

    except (TypeError, ValueError, OverflowError):
        return None


def validate_recovery_evidence(
    event: AuditEvent, events_by_id: dict[int, AuditEvent]
) -> list[str]:
    """Reconstruct evidence available before a committed mutation."""
    violations = []

    def reject(message: str) -> None:
        violations.append(f"Event {event.id}: {message}")

    payload = event.payload

    if not isinstance(payload, dict):
        reject("Malformed recovery payload")
        return violations

    action = payload.get("action")
    references = payload.get("evidence_event_ids")

    if not isinstance(action, str) or action not in ALLOWED_RECOVERY_ACTIONS:
        reject("Unsupported recovery action")
        return violations

    if (
        not isinstance(references, list)
        or not references
        or any(type(ref) is not int for ref in references)
    ):
        reject("Missing or invalid inspection references")
        return violations

    if len(references) != len(set(references)):
        reject("Duplicate inspection references")
        return violations

    evidence = []
    previous_recoveries = []
    historical_events = sorted(
        events_by_id.values(), key=lambda item: item.id, reverse=True
    )

    for candidate in historical_events:
        if candidate.id >= event.id or candidate.run_id != event.run_id:
            continue

        observation = candidate.payload

        if not isinstance(observation, dict):
            continue

        if observation.get("incident_id") != payload.get("incident_id"):
            continue

        if candidate.event_type == "recovery_applied":
            previous_recoveries.append(candidate)
            continue

        if candidate.event_type != "agent_tool_completed":
            continue

        age = historical_age(candidate.timestamp, event.timestamp)

        if age is None or not 0 <= age <= MAX_EVIDENCE_AGE_SECONDS:
            continue

        tool = observation.get("tool")

        if not isinstance(tool, str) or tool not in TRUSTED_EVIDENCE_TOOLS:
            continue

        result = observation.get("result")

        if (
            not isinstance(result, dict)
            or result.get("success") is not True
            or result.get("tool") != tool
            or not isinstance(result.get("data"), dict)
        ):
            continue

        evidence.append(
            {
                "event_id": candidate.id,
                "tool": tool,
                "step": observation.get("step"),
                "timestamp": candidate.timestamp,
                "data": result["data"],
            }
        )

    expected_references = set()

    try:
        if action == "restart_worker":
            expected_references.add(
                require_worker_evidence(evidence, previous_recoveries)
            )

            if payload.get("before") != {"worker_enabled": False} or payload.get(
                "after"
            ) != {"worker_enabled": True}:
                reject("Invalid worker state transition")

        else:
            changes = payload.get("changes")

            if not isinstance(changes, list) or not changes:
                reject("Missing recovery changes")
                return violations

            if payload.get("affected_jobs") != len(changes):
                reject("Affected job count mismatch")

            seen_jobs = set()

            for change in changes:
                if not isinstance(change, dict):
                    reject("Malformed recovery change")
                    continue

                job_id = change.get("job_id")
                order_id = change.get("order_id")

                if not isinstance(job_id, str) or not isinstance(order_id, str):
                    reject("Invalid recovery identifiers")
                    continue

                if job_id in seen_jobs:
                    reject("Duplicate recovery job target")
                    continue

                seen_jobs.add(job_id)
                required_ids = require_job_evidence(
                    action, job_id, evidence, previous_recoveries
                )
                expected_references.update(required_ids)
                observation = queue_observation(evidence, job_id, after_event_id=0)

                if observation is None:
                    reject("Missing queue observation")
                    continue

                job = observation["job"]

                if job.get("order_id") != order_id:
                    reject("Inspected order identity mismatch")

                if job.get("transaction_id") != change.get("transaction_id"):
                    reject("Inspected transaction identity mismatch")

                before = change.get("before")
                after = change.get("after")

                if not isinstance(before, dict) or not isinstance(after, dict):
                    reject("Malformed recovery state transition")
                    continue

                expected_before = {
                    "job_status": job.get("job_status"),
                    "order_status": job.get("order_status"),
                    "attempts": job.get("attempts"),
                    "ledger_exists": job.get("ledger_exists"),
                }

                if before != expected_before:
                    reject("Recovery pre-state differs from inspection")

                job_status, order_status, ledger_exists = EXPECTED_TRANSITIONS[action]

                expected_after = {
                    "job_status": job_status,
                    "order_status": order_status,
                    "attempts": before.get("attempts"),
                    "ledger_exists": ledger_exists,
                }

                if after != expected_after:
                    reject("Invalid recovery state transition")

    except PolicyViolation as exc:
        reject(f"Historical authorization failed: {exc}")

    except (TypeError, ValueError, KeyError, AttributeError):
        reject("Malformed historical inspection evidence")

    if set(references) != expected_references:
        reject("Recovery evidence reference mismatch")

    return violations
