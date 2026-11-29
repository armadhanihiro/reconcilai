"""Independent business verification exposed as a bounded agent tool."""

import asyncio
import time

from pydantic import BaseModel, Field

from app.database.audit import record_event
from app.database.models import AgentRun
from app.database.repositories import SystemStateRepository
from app.database.session import read_snapshot
from app.tools.contracts import ToolArguments, ToolCategory, ToolContext, ToolDefinition
from app.tools.registry import ToolRegistry
from app.verifier.engine import VerificationError, verify_run


class VerificationArguments(ToolArguments):
    """Bounded verification request."""

    wait_seconds: int = Field(default=10, ge=0, le=30)


async def ensure_verification_allowed(context: ToolContext) -> None:
    """Reject verification outside an active authorized run."""
    async with read_snapshot() as session:
        run = await session.get(AgentRun, context.run_id)

        if (
            run is None
            or run.status != "running"
            or run.incident_id != context.incident_id
        ):
            raise VerificationError("Verification requires an authorized active run")

        kill_switch = await SystemStateRepository.get(session, "kill_switch", "true")

        if kill_switch != "false":
            raise VerificationError("Verification interrupted by emergency stop")


def processing_may_progress(report) -> bool:
    """Determine whether waiting could resolve unfinished processing."""
    checks = {check.name: check for check in report.checks}
    required_checks = (
        "order_conservation",
        "transaction_uniqueness",
        "policy_compliance",
    )

    if not all(checks[name].passed for name in required_checks):
        return False

    financial = checks["financial_integrity"]

    if financial.evidence.get("conflicting_transaction_ids"):
        return False

    if (
        financial.evidence["observed_order_amount_cents"]
        != financial.evidence["expected_amount_cents"]
    ):
        return False

    progress = checks["processing_progress"]

    return (
        not progress.passed
        and progress.evidence.get("worker_enabled") is True
        and bool(progress.evidence.get("unresolved_order_ids"))
    )


async def request_verification(arguments: BaseModel, context: ToolContext) -> dict:
    """Poll actual business state without performing recovery mutations."""
    args = VerificationArguments.model_validate(arguments.model_dump())
    started_at = time.monotonic()
    deadline = started_at + args.wait_seconds
    attempts = 0
    await ensure_verification_allowed(context)
    await record_event(
        "verification_started",
        {
            "incident_id": context.incident_id,
            "wait_seconds": args.wait_seconds,
        },
        run_id=context.run_id,
    )

    while True:
        await ensure_verification_allowed(context)

        report = await verify_run(context.run_id)
        attempts += 1

        if report.passed:
            break

        remaining = deadline - time.monotonic()

        if remaining <= 0:
            break

        if not processing_may_progress(report):
            break

        await asyncio.sleep(min(0.5, remaining))

    await ensure_verification_allowed(context)

    result = {
        **report.to_dict(),
        "verification_attempts": attempts,
        "elapsed_seconds": round(time.monotonic() - started_at, 3),
        "finalization_required": report.passed,
    }

    await record_event("verification_completed", result, run_id=context.run_id)
    return result


def register_verification_tools(registry: ToolRegistry) -> None:
    registry.register(
        ToolDefinition(
            name="request_verification",
            description=(
                "Independently verify actual business recovery "
                "against six deterministic invariants. "
                "Optionally wait up to 30 seconds for pending "
                "worker processing. Inspect failed invariants "
                "before attempting further recovery. "
                "A successful tool invocation does not mean "
                "verification passed; inspect the passed field."
            ),
            category=ToolCategory.VERIFICATION,
            arguments_model=VerificationArguments,
            handler=request_verification,
        )
    )
