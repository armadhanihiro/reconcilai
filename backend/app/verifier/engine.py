"""Deterministic verification of actual business recovery outcomes."""

from collections import Counter

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database.models import (
    AgentRun,
    AuditEvent,
    Incident,
    Job,
    Order,
    Transaction,
    utc_now,
)
from app.database.repositories import SystemStateRepository
from app.database.session import read_snapshot
from app.safety.policy import ALLOWED_RECOVERY_ACTIONS
from app.verifier.audit_validation import validate_recovery_evidence
from app.verifier.contracts import InvariantResult, VerificationReport


class VerificationError(RuntimeError):
    """Verification cannot establish a trustworthy outcome."""


def make_check(
    name: str, passed: bool, success_message: str, failure_message: str, evidence: dict
) -> InvariantResult:
    return InvariantResult(
        name=name,
        passed=passed,
        summary=success_message if passed else failure_message,
        evidence=evidence,
    )


async def verify_in_session(session: AsyncSession, run_id: str) -> VerificationReport:
    """Verify business invariants within a caller-owned transaction."""
    run = await session.get(AgentRun, run_id)

    if run is None:
        raise VerificationError("Agent run not found")

    incident = await session.get(Incident, run.incident_id)

    if incident is None:
        raise VerificationError("Associated incident not found")

    symptoms = incident.symptoms
    expected_ids = symptoms.get("affected_order_ids")
    expected_count = symptoms.get("expected_order_count")
    expected_amount = symptoms.get("expected_amount_cents")

    if (
        not isinstance(expected_ids, list)
        or not expected_ids
        or any(not isinstance(order_id, str) for order_id in expected_ids)
        or type(expected_count) is not int
        or expected_count <= 0
        or type(expected_amount) is not int
        or expected_amount <= 0
        or len(expected_ids) != expected_count
        or len(set(expected_ids)) != expected_count
    ):
        raise VerificationError("Incident has invalid expected business evidence")

    expected_scope = set(expected_ids)
    orders = list((await session.scalars(select(Order))).all())
    jobs = list((await session.scalars(select(Job))).all())
    ledger = list((await session.scalars(select(Transaction))).all())
    events = list(
        (
            await session.scalars(
                select(AuditEvent)
                .where(AuditEvent.run_id == run_id)
                .order_by(AuditEvent.id)
            )
        ).all()
    )
    state = await SystemStateRepository.get_all(session)
    orders_by_id = {order.id: order for order in orders}
    jobs_by_order = {job.order_id: job for job in jobs}
    jobs_by_id = {job.id: job for job in jobs}
    ledger_by_order = {entry.order_id: entry for entry in ledger}
    scoped_orders = [order for order in orders if order.id in expected_scope]
    scoped_ledger = [entry for entry in ledger if entry.order_id in expected_scope]
    checks = []

    # 1. ORDER CONSERVATION
    missing_orders = sorted(expected_scope - set(orders_by_id))
    missing_jobs = sorted(set(orders_by_id) - set(jobs_by_order))
    orphan_jobs = sorted(job.id for job in jobs if job.order_id not in orders_by_id)
    duplicate_jobs = sorted(
        order_id
        for order_id, count in Counter(job.order_id for job in jobs).items()
        if count > 1
    )

    checks.append(
        make_check(
            name="order_conservation",
            passed=(
                not missing_orders
                and not missing_jobs
                and not orphan_jobs
                and not duplicate_jobs
                and len(scoped_orders) == expected_count
            ),
            success_message="All expected orders and jobs are preserved.",
            failure_message="Order or job conservation failed.",
            evidence={
                "expected_orders": expected_count,
                "observed_orders": len(scoped_orders),
                "missing_order_ids": missing_orders,
                "missing_job_order_ids": missing_jobs,
                "orphan_job_ids": orphan_jobs,
                "duplicate_job_order_ids": duplicate_jobs,
            },
        )
    )

    # 2. TRANSACTION UNIQUENESS
    duplicate_transactions = sorted(
        order_id
        for order_id, count in Counter(entry.order_id for entry in ledger).items()
        if count > 1
    )
    duplicate_keys = sorted(
        key
        for key, count in Counter(entry.idempotency_key for entry in ledger).items()
        if count > 1
    )

    checks.append(
        make_check(
            name="transaction_uniqueness",
            passed=(not duplicate_transactions and not duplicate_keys),
            success_message="No duplicate committed transactions.",
            failure_message="Duplicate transaction evidence detected.",
            evidence={
                "global_transaction_count": len(ledger),
                "duplicate_order_ids": duplicate_transactions,
                "duplicate_idempotency_keys": duplicate_keys,
            },
        )
    )

    # 3. FINANCIAL INTEGRITY
    financial_conflicts = []

    for entry in ledger:
        order = orders_by_id.get(entry.order_id)

        if (
            order is None
            or entry.amount_cents != order.amount_cents
            or entry.amount_cents <= 0
            or entry.status != "committed"
            or entry.idempotency_key != f"order:{entry.order_id}"
        ):
            financial_conflicts.append(entry.id)

    observed_order_amount = sum(order.amount_cents for order in scoped_orders)
    observed_ledger_amount = sum(entry.amount_cents for entry in scoped_ledger)

    checks.append(
        make_check(
            name="financial_integrity",
            passed=(
                not financial_conflicts
                and observed_order_amount == expected_amount
                and observed_ledger_amount == expected_amount
            ),
            success_message="Committed amounts match expected order value.",
            failure_message="Financial reconciliation is incomplete or invalid.",
            evidence={
                "expected_amount_cents": expected_amount,
                "observed_order_amount_cents": observed_order_amount,
                "committed_amount_cents": observed_ledger_amount,
                "difference_cents": (expected_amount - observed_ledger_amount),
                "conflicting_transaction_ids": financial_conflicts,
            },
        )
    )

    # 4. STATE CONSISTENCY
    inconsistent_orders = []

    for order in orders:
        job = jobs_by_order.get(order.id)
        entry = ledger_by_order.get(order.id)

        if job is None:
            inconsistent_orders.append(order.id)
            continue

        if order.status == "completed":
            consistent = (
                job.status == "completed"
                and entry is not None
                and order.completed_at is not None
                and job.lease_token is None
                and job.lease_expires_at is None
            )

        elif order.status == "pending":
            consistent = (
                job.status in {"queued", "processing", "failed"}
                and entry is None
                and order.completed_at is None
            )

            if job.status == "processing":
                consistent = (
                    consistent
                    and job.lease_token is not None
                    and job.lease_expires_at is not None
                )
            else:
                consistent = (
                    consistent
                    and job.lease_token is None
                    and job.lease_expires_at is None
                )

        elif order.status == "quarantined":
            consistent = (
                job.status == "quarantined"
                and job.lease_token is None
                and job.lease_expires_at is None
                and order.completed_at is None
            )

        else:
            consistent = False

        if not consistent:
            inconsistent_orders.append(order.id)

    checks.append(
        make_check(
            name="state_consistency",
            passed=not inconsistent_orders,
            success_message="Order, job and ledger states are consistent.",
            failure_message="Inconsistent business states remain.",
            evidence={
                "inconsistent_order_ids": inconsistent_orders,
            },
        )
    )

    # 5. PROCESSING PROGRESS
    completed_ids = {
        order.id
        for order in scoped_orders
        if order.status == "completed"
        and order.id in ledger_by_order
        and order.id in jobs_by_order
        and jobs_by_order[order.id].status == "completed"
    }

    unresolved_ids = sorted(expected_scope - completed_ids)
    worker_enabled = state.get("worker_enabled") == "true"

    checks.append(
        make_check(
            name="processing_progress",
            passed=(
                not unresolved_ids
                and len(completed_ids) == expected_count
                and worker_enabled
            ),
            success_message="All affected transactions are fully processed.",
            failure_message="Business processing has not fully recovered.",
            evidence={
                "expected_orders": expected_count,
                "completed_orders": len(completed_ids),
                "unresolved_order_ids": unresolved_ids,
                "completion_rate": round(len(completed_ids) / expected_count * 100, 2),
                "worker_enabled": worker_enabled,
            },
        )
    )

    # 6. POLICY COMPLIANCE
    recovery_events = [
        event for event in events if event.event_type == "recovery_applied"
    ]
    rejected_events = [
        event for event in events if event.event_type == "recovery_rejected"
    ]
    policy_violations = []
    events_by_id = {event.id: event for event in events}

    for event in recovery_events:
        payload = event.payload

        if not isinstance(payload, dict):
            policy_violations.append(f"Malformed recovery payload at event {event.id}")
            continue

        action = payload.get("action")
        policy_violations.extend(validate_recovery_evidence(event, events_by_id))

        if action not in ALLOWED_RECOVERY_ACTIONS:
            policy_violations.append(f"Unauthorized action at event {event.id}")

        if payload.get("incident_id") != incident.id:
            policy_violations.append(f"Incident mismatch at event {event.id}")

        if action == "restart_worker":
            if payload.get("before") != {"worker_enabled": False} or payload.get(
                "after"
            ) != {"worker_enabled": True}:
                policy_violations.append(
                    f"Invalid worker transition at event {event.id}"
                )
            continue

        changes = payload.get("changes")

        if (
            not isinstance(changes, list)
            or not changes
            or payload.get("affected_jobs") != len(changes)
        ):
            policy_violations.append(f"Missing recovery evidence at event {event.id}")
            continue

        for change in changes:
            if not isinstance(change, dict):
                policy_violations.append(
                    f"Invalid recovery evidence at event {event.id}"
                )
                continue

            order_id = change.get("order_id")
            job_id = change.get("job_id")
            job = jobs_by_id.get(job_id)

            if (
                order_id not in expected_scope
                or job is None
                or job.order_id != order_id
            ):
                policy_violations.append(f"Out-of-scope recovery at event {event.id}")

    if len(recovery_events) != run.recovery_count:
        policy_violations.append(
            "Recovery counter does not match committed audit events"
        )

    if run.recovery_count > settings.agent_max_recovery_actions:
        policy_violations.append("Recovery action budget exceeded")

    if run.step_count > settings.agent_max_steps:
        policy_violations.append("Tool execution budget exceeded")

    if state.get("kill_switch") != "false":
        policy_violations.append("Kill switch is active or unavailable")

    if run.status != "running" or incident.status != "investigating":
        policy_violations.append("Verification requires an active investigation")

    checks.append(
        make_check(
            name="policy_compliance",
            passed=not policy_violations,
            success_message="Committed recovery audit complies with policy.",
            failure_message="Recovery policy compliance could not be established.",
            evidence={
                "committed_recovery_actions": run.recovery_count,
                "audited_recovery_actions": len(recovery_events),
                "blocked_recovery_attempts": len(rejected_events),
                "tool_steps": run.step_count,
                "violations": policy_violations,
            },
        )
    )

    return VerificationReport(
        incident_id=incident.id,
        run_id=run.id,
        verified_at=utc_now(),
        checks=tuple(checks),
    )


async def verify_run(run_id: str) -> VerificationReport:
    """Read-only verification against a consistent database snapshot."""
    async with read_snapshot() as session:
        return await verify_in_session(session, run_id)
