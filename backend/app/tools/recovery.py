"""Bounded, transactional business recovery operations."""

from datetime import datetime, timezone

from pydantic import BaseModel
from sqlalchemy import select

from app.database.audit import append_event
from app.database.models import Job, Order, Transaction, utc_now
from app.database.repositories import SystemStateRepository
from app.database.session import transaction
from app.safety.evidence import authorize_inspection_evidence
from app.safety.policy import MAX_JOB_ATTEMPTS, authorize_recovery, require_precondition
from app.tools.contracts import (
    BatchJobArguments,
    RecoveryArguments,
    ToolCategory,
    ToolContext,
    ToolDefinition,
)
from app.tools.registry import ToolRegistry


def lease_expired(job: Job) -> bool:
    if job.lease_expires_at is None:
        return False

    return datetime.fromisoformat(job.lease_expires_at) <= datetime.now(timezone.utc)


def ledger_matches(order: Order, ledger: Transaction) -> bool:
    return (
        ledger.status == "committed"
        and ledger.order_id == order.id
        and ledger.amount_cents == order.amount_cents
        and ledger.idempotency_key == f"order:{order.id}"
    )


def clear_lease(job: Job) -> None:
    job.lease_token = None
    job.lease_expires_at = None
    job.updated_at = utc_now()


async def restart_worker(arguments: BaseModel, context: ToolContext) -> dict:
    """Enable the transaction worker without changing ledger data."""
    args = RecoveryArguments.model_validate(arguments.model_dump())

    async with transaction() as session:
        run = await authorize_recovery(session, context, "restart_worker")
        enabled = await SystemStateRepository.get(session, "worker_enabled", "false")

        require_precondition(
            enabled == "false",
            "WORKER_ALREADY_ENABLED",
            "Worker processing is already enabled",
        )
        evidence_ids = await authorize_inspection_evidence(
            session, context, "restart_worker"
        )
        await SystemStateRepository.set(session, "worker_enabled", "true")
        run.recovery_count += 1

        await append_event(
            session,
            "recovery_applied",
            {
                "action": "restart_worker",
                "incident_id": context.incident_id,
                "reason": args.reason,
                "evidence_event_ids": evidence_ids,
                "before": {"worker_enabled": False},
                "after": {"worker_enabled": True},
            },
            run_id=context.run_id,
        )

        return {
            "worker_enabled": True,
            "message": "Worker processing enabled",
            "recovery_count": run.recovery_count,
        }


async def recover_jobs(action: str, arguments: BaseModel, context: ToolContext) -> dict:
    """Apply a batch recovery operation atomically."""
    args = BatchJobArguments.model_validate(arguments.model_dump())

    async with transaction() as session:
        run = await authorize_recovery(session, context, action, args.job_ids)
        changes = []

        for job_id in args.job_ids:
            job = await session.get(Job, job_id)
            order = await session.get(Order, job.order_id)
            ledger = await session.scalar(
                select(Transaction).where(Transaction.order_id == order.id)
            )

            require_precondition(
                order.status == "pending",
                "ORDER_NOT_PENDING",
                f"Order is not pending: {order.id}",
            )

            before = {
                "job_status": job.status,
                "order_status": order.status,
                "attempts": job.attempts,
                "ledger_exists": ledger is not None,
            }

            if action == "release_stale_jobs":
                require_precondition(
                    job.status == "processing" and lease_expired(job),
                    "LEASE_NOT_EXPIRED",
                    f"Job has no expired processing lease: {job.id}",
                )
                require_precondition(
                    ledger is None,
                    "LEDGER_ALREADY_EXISTS",
                    "Committed transactions must be reconciled",
                )
                require_precondition(
                    job.attempts < MAX_JOB_ATTEMPTS,
                    "RETRY_LIMIT_REACHED",
                    f"Job retry limit reached: {job.id}",
                )

                job.status = "queued"
                job.last_error = None

            elif action == "retry_jobs":
                require_precondition(
                    job.status == "failed",
                    "JOB_NOT_FAILED",
                    f"Job is not failed: {job.id}",
                )
                require_precondition(
                    ledger is None,
                    "LEDGER_ALREADY_EXISTS",
                    "Committed transactions must be reconciled",
                )
                require_precondition(
                    job.attempts < MAX_JOB_ATTEMPTS,
                    "RETRY_LIMIT_REACHED",
                    f"Job retry limit reached: {job.id}",
                )

                job.status = "queued"
                job.last_error = None

            elif action == "reconcile_jobs":
                require_precondition(
                    job.status in {"queued", "failed"}
                    or (job.status == "processing" and lease_expired(job)),
                    "ACTIVE_OR_INVALID_JOB",
                    "Cannot reconcile an active or invalid job",
                )

                require_precondition(
                    ledger is not None,
                    "MISSING_LEDGER",
                    "Reconciliation requires committed evidence",
                )
                require_precondition(
                    ledger_matches(order, ledger),
                    "LEDGER_INTEGRITY_CONFLICT",
                    "Committed evidence does not match the order",
                )

                order.status = "completed"
                order.completed_at = utc_now()

                job.status = "completed"
                job.last_error = None

            elif action == "quarantine_jobs":
                require_precondition(
                    job.status in {"queued", "failed"}
                    or (job.status == "processing" and lease_expired(job)),
                    "ACTIVE_OR_INVALID_JOB",
                    "Cannot quarantine an active or invalid job",
                )

                integrity_conflict = ledger is not None and not ledger_matches(
                    order, ledger
                )
                require_precondition(
                    integrity_conflict,
                    "NO_INTEGRITY_CONFLICT",
                    "Quarantine requires an integrity conflict",
                )

                job.status = "quarantined"
                order.status = "quarantined"
                job.last_error = "Financial integrity conflict"

            clear_lease(job)

            changes.append(
                {
                    "job_id": job.id,
                    "order_id": order.id,
                    "transaction_id": (ledger.id if ledger else None),
                    "before": before,
                    "after": {
                        "job_status": job.status,
                        "order_status": order.status,
                        "attempts": job.attempts,
                        "ledger_exists": ledger is not None,
                    },
                }
            )

        evidence_ids = await authorize_inspection_evidence(
            session, context, action, args.job_ids
        )
        run.recovery_count += 1

        await append_event(
            session,
            "recovery_applied",
            {
                "action": action,
                "incident_id": context.incident_id,
                "reason": args.reason,
                "evidence_event_ids": evidence_ids,
                "changes": changes,
                "affected_jobs": len(changes),
            },
            run_id=context.run_id,
        )

        return {
            "affected_jobs": len(changes),
            "changes": changes,
            "recovery_count": run.recovery_count,
        }


async def release_stale_jobs(arguments: BaseModel, context: ToolContext) -> dict:
    return await recover_jobs("release_stale_jobs", arguments, context)


async def retry_jobs(arguments: BaseModel, context: ToolContext) -> dict:
    return await recover_jobs("retry_jobs", arguments, context)


async def reconcile_jobs(arguments: BaseModel, context: ToolContext) -> dict:
    return await recover_jobs("reconcile_jobs", arguments, context)


async def quarantine_jobs(arguments: BaseModel, context: ToolContext) -> dict:
    return await recover_jobs("quarantine_jobs", arguments, context)


def register_recovery_tools(registry: ToolRegistry) -> None:
    definitions = [
        ToolDefinition(
            name="restart_worker",
            description=(
                "Enable disabled worker processing. Requires an evidence-based reason."
            ),
            category=ToolCategory.RECOVERY,
            arguments_model=RecoveryArguments,
            handler=restart_worker,
        ),
        ToolDefinition(
            name="release_stale_jobs",
            description=(
                "Return expired processing jobs without "
                "committed transactions to the queue."
            ),
            category=ToolCategory.RECOVERY,
            arguments_model=BatchJobArguments,
            handler=release_stale_jobs,
        ),
        ToolDefinition(
            name="retry_jobs",
            description=(
                "Retry failed jobs without committed "
                "transactions within the retry limit."
            ),
            category=ToolCategory.RECOVERY,
            arguments_model=BatchJobArguments,
            handler=retry_jobs,
        ),
        ToolDefinition(
            name="reconcile_jobs",
            description=(
                "Complete unresolved orders using valid "
                "existing committed ledger evidence. "
                "Does not create another transaction."
            ),
            category=ToolCategory.RECOVERY,
            arguments_model=BatchJobArguments,
            handler=reconcile_jobs,
        ),
        ToolDefinition(
            name="quarantine_jobs",
            description=(
                "Isolate unresolved jobs with confirmed financial integrity conflicts."
            ),
            category=ToolCategory.RECOVERY,
            arguments_model=BatchJobArguments,
            handler=quarantine_jobs,
        ),
    ]

    for definition in definitions:
        registry.register(definition)
