"""Deterministic authorization for business recovery actions."""

from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database.models import AgentRun, Incident, Job
from app.database.repositories import SystemStateRepository
from app.tools.contracts import ToolContext

ALLOWED_RECOVERY_ACTIONS = frozenset(
    {
        "restart_worker",
        "release_stale_jobs",
        "retry_jobs",
        "reconcile_jobs",
        "quarantine_jobs",
    }
)

MAX_JOB_ATTEMPTS = 3
MAX_RECOVERY_BATCH_SIZE = 100


class PolicyViolation(RuntimeError):
    """A deterministic recovery policy rejected an action."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


async def authorize_recovery(
    session: AsyncSession,
    context: ToolContext,
    action: str,
    job_ids: list[str] | None = None,
) -> AgentRun:
    """Authorize an action inside its mutation transaction."""
    if action not in ALLOWED_RECOVERY_ACTIONS:
        raise PolicyViolation(
            "ACTION_NOT_ALLOWED", "Recovery action is not allowlisted"
        )

    kill_switch = await SystemStateRepository.get(session, "kill_switch", "true")

    if kill_switch != "false":
        raise PolicyViolation(
            "KILL_SWITCH_ACTIVE", "Recovery is disabled by the kill switch"
        )

    run = await session.get(AgentRun, context.run_id)

    if run is None or run.status != "running":
        raise PolicyViolation("RUN_NOT_ACTIVE", "Recovery requires an active agent run")

    if run.incident_id != context.incident_id:
        raise PolicyViolation(
            "INCIDENT_MISMATCH", "Agent run does not belong to this incident"
        )

    incident = await session.get(Incident, context.incident_id)

    if incident is None or incident.status != "investigating":
        raise PolicyViolation(
            "INCIDENT_NOT_ACTIVE", "Incident is not under active investigation"
        )

    elapsed = (
        datetime.now(timezone.utc) - datetime.fromisoformat(run.started_at)
    ).total_seconds()

    if elapsed >= settings.agent_timeout_seconds:
        raise PolicyViolation("RUN_TIMEOUT", "Agent execution deadline has expired")

    if run.recovery_count >= settings.agent_max_recovery_actions:
        raise PolicyViolation(
            "RECOVERY_BUDGET_EXHAUSTED", "Maximum recovery action budget reached"
        )

    if run.step_count > settings.agent_max_steps:
        raise PolicyViolation(
            "STEP_BUDGET_EXHAUSTED", "Maximum tool execution budget exceeded"
        )

    scope = incident.symptoms.get("affected_order_ids")

    if (
        not isinstance(scope, list)
        or not scope
        or any(not isinstance(order_id, str) or not order_id for order_id in scope)
        or len(set(scope)) != len(scope)
    ):
        raise PolicyViolation(
            "INVALID_INCIDENT_SCOPE", "Incident recovery scope is invalid"
        )

    affected_orders = set(scope)

    if not affected_orders:
        raise PolicyViolation(
            "EMPTY_INCIDENT_SCOPE", "Incident has no authorized recovery targets"
        )

    if job_ids is not None:
        if (
            not job_ids
            or len(job_ids) > MAX_RECOVERY_BATCH_SIZE
            or len(set(job_ids)) != len(job_ids)
        ):
            raise PolicyViolation(
                "INVALID_RECOVERY_BATCH", "Recovery batch violates safety limits"
            )

        jobs = list(
            (await session.scalars(select(Job).where(Job.id.in_(job_ids)))).all()
        )

        if len(jobs) != len(job_ids):
            raise PolicyViolation(
                "JOB_NOT_FOUND", "One or more requested jobs do not exist"
            )

        if any(job.order_id not in affected_orders for job in jobs):
            raise PolicyViolation(
                "OUTSIDE_INCIDENT_SCOPE",
                "Recovery target is outside the incident scope",
            )
    return run


def require_precondition(condition: bool, code: str, message: str) -> None:
    """Reject a mutation when its required evidence is absent."""
    if not condition:
        raise PolicyViolation(code, message)
