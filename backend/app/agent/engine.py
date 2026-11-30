"""Bounded autonomous agent execution engine."""

import asyncio
import logging
from dataclasses import asdict, replace

from app.agent.contracts import (
    AgentDecision,
    AgentProtocolError,
    AgentProviderError,
    AgentProviderTimeout,
    validate_agent_decision,
)
from app.agent.cost import estimate_generation_cost
from app.agent.guard import ExecutionGuard
from app.agent.prompts import build_initial_message
from app.agent.provider import AgentProvider
from app.agent.runtime import (
    ExecutionBudget,
    ExecutionHalted,
    ExecutionLimits,
    ExecutionOutcome,
    TerminationReason,
)
from app.config import settings
from app.database.audit import append_event, record_event
from app.database.models import AgentRun
from app.database.session import transaction
from app.tools.contracts import ToolCategory, ToolContext
from app.tools.registry import ToolRegistry

logger = logging.getLogger(__name__)


class AutonomousAgentEngine:
    """Coordinate model decisions and authorized tool execution."""

    def __init__(
        self,
        provider: AgentProvider,
        registry: ToolRegistry,
        context: ToolContext,
        limits: ExecutionLimits | None = None,
    ) -> None:
        self.provider = provider
        self.registry = registry
        self.context = context
        self.limits = limits or ExecutionLimits(
            max_steps=settings.agent_max_steps,
            max_recovery_actions=(settings.agent_max_recovery_actions),
            timeout_seconds=settings.agent_timeout_seconds,
        )
        self.budget = ExecutionBudget(self.limits)
        self.guard = ExecutionGuard(self.budget)
        self._started = False
        self._tool_categories = {
            definition.name: definition.category for definition in registry.list_tools()
        }

    def request_stop(
        self, reason: TerminationReason = TerminationReason.CANCELLED
    ) -> None:
        """Cancel the current operation and prevent further work."""
        self.guard.request_stop(reason)

    async def _audit(self, event_type: str, payload: dict) -> None:
        await record_event(
            event_type=event_type,
            payload={
                "incident_id": self.context.incident_id,
                **payload,
            },
            run_id=self.context.run_id,
        )

    async def _checkpoint(self) -> None:
        await self.guard.run_bounded(self.guard.checkpoint())

    async def _record_decision(self, decision: AgentDecision) -> None:
        stats = self.budget.stats
        usage = decision.usage

        stats.decisions += 1
        stats.input_tokens += usage.input_tokens
        stats.output_tokens += usage.output_tokens
        stats.thinking_tokens += usage.thinking_tokens
        stats.total_tokens += usage.total_tokens

        model = getattr(self.provider, "active_model", None)

        if not isinstance(model, str):
            model = None

        estimated_cost = estimate_generation_cost(
            model=model,
            input_tokens=decision.usage.input_tokens,
            output_tokens=decision.usage.output_tokens,
            thinking_tokens=decision.usage.thinking_tokens,
        )

        await self._audit(
            "agent_decision",
            {
                "decision_number": self.budget.stats.decisions,
                "summary": decision.text,
                "finish_reason": decision.finish_reason,
                "model": model,
                "fallback_used": getattr(self.provider, "fallback_used", False) is True,
                "tool_calls": [asdict(call) for call in decision.tool_calls],
                "usage": asdict(usage),
                "cumulative_usage": {
                    "input_tokens": stats.input_tokens,
                    "output_tokens": stats.output_tokens,
                    "thinking_tokens": stats.thinking_tokens,
                    "total_tokens": stats.total_tokens,
                },
                "estimated_cost_usd": estimated_cost,
                "remaining_steps": (self.budget.remaining_steps),
                "remaining_recoveries": (self.budget.remaining_recoveries),
                "elapsed_seconds": round(self.budget.elapsed_seconds, 3),
            },
        )

    def _validate_batch(self, decision: AgentDecision) -> None:
        """Reject oversized batches before any tool executes."""
        calls = decision.tool_calls
        categories = {self._tool_categories.get(call.name) for call in calls}

        if (
            ToolCategory.INSPECTION in categories
            and ToolCategory.RECOVERY in categories
        ):
            raise AgentProtocolError(
                "Inspection and recovery require separate decision turns"
            )

        if len(calls) > 1 and any(
            self._tool_categories.get(call.name) == ToolCategory.VERIFICATION
            for call in calls
        ):
            raise AgentProtocolError(
                "Verification must be requested as a standalone tool call"
            )

        if len(calls) > self.budget.remaining_steps:
            raise ExecutionHalted(
                TerminationReason.STEP_BUDGET_EXHAUSTED,
                "Requested tool batch exceeds remaining budget",
            )

        recovery_calls = sum(
            self._tool_categories.get(call.name) == ToolCategory.RECOVERY
            for call in calls
        )

        if recovery_calls > self.budget.remaining_recoveries:
            raise ExecutionHalted(
                TerminationReason.RECOVERY_BUDGET_EXHAUSTED,
                "Requested recovery batch exceeds remaining budget",
            )

    async def _record_tool_request(self, payload: dict) -> None:
        """Persist tool admission and execution progress atomically."""
        async with transaction() as session:
            run = await session.get(AgentRun, self.context.run_id)

            if run is None or run.status != "running":
                raise ExecutionHalted(
                    TerminationReason.ESCALATED, "Persistent agent run is not active"
                )

            step = payload["step"]

            if step <= run.step_count:
                raise AgentProtocolError("Tool execution step is not monotonic")

            run.step_count = step
            await append_event(
                session,
                event_type="agent_tool_requested",
                payload={
                    "incident_id": self.context.incident_id,
                    **payload,
                },
                run_id=self.context.run_id,
            )

    async def _execute_loop(self) -> tuple[TerminationReason, str]:
        await self._checkpoint()

        initial_message = build_initial_message(
            max_steps=self.limits.max_steps,
            max_recovery_actions=(self.limits.max_recovery_actions),
            timeout_seconds=int(self.limits.timeout_seconds),
        )

        decision = await self.guard.run_bounded(self.provider.start(initial_message))

        while True:
            await self._checkpoint()
            validate_agent_decision(decision)
            await self._record_decision(decision)

            if not decision.has_tool_calls:
                if not decision.text.strip():
                    raise AgentProtocolError(
                        "Model returned an empty terminal decision"
                    )

                return (TerminationReason.VERIFICATION_REQUIRED, decision.text)

            self._validate_batch(decision)
            results = []

            for call in decision.tool_calls:
                await self._checkpoint()
                is_recovery = (
                    self._tool_categories.get(call.name) == ToolCategory.RECOVERY
                )
                self.budget.reserve_tool_call(recovery=is_recovery)
                step = self.budget.stats.tool_calls

                await self._record_tool_request(
                    {
                        "step": step,
                        "tool": call.name,
                        "arguments": call.arguments,
                        "call_id": call.call_id,
                        "recovery": is_recovery,
                    },
                )

                await self._checkpoint()
                result = await self.guard.run_bounded(
                    self.registry.execute(call.name, call.arguments, self.context)
                )
                self.budget.record_tool_result(
                    success=result.success, recovery=is_recovery
                )

                await self._audit(
                    "agent_tool_completed",
                    {
                        "step": step,
                        "tool": call.name,
                        "call_id": call.call_id,
                        "recovery": is_recovery,
                        "result": result.model_dump(mode="json"),
                        "stats": asdict(self.budget.stats),
                    },
                )

                results.append(result)

                if (
                    self._tool_categories.get(call.name) == ToolCategory.VERIFICATION
                    and call.name == "request_verification"
                    and result.success
                    and result.data.get("passed") is True
                ):
                    await self._checkpoint()
                    return (
                        TerminationReason.VERIFICATION_PASSED,
                        "Independent verification passed. "
                        "Atomic final verification is required.",
                    )

            await self._checkpoint()
            decision = await self.guard.run_bounded(self.provider.respond(results))

    async def run(self) -> ExecutionOutcome:
        """Execute once and return an explicit terminal outcome."""
        if self._started:
            raise RuntimeError("Agent engine instances are single-use")

        self._started = True
        reason = TerminationReason.INTERNAL_ERROR
        message = "Agent execution did not complete"

        try:
            await self._audit(
                "agent_execution_started",
                {
                    "limits": asdict(self.limits),
                },
            )

            reason, message = await self._execute_loop()

        except ExecutionHalted as exc:
            reason = exc.reason
            message = str(exc)

        except AgentProviderTimeout as exc:
            reason = TerminationReason.PROVIDER_ERROR
            message = str(exc)

        except AgentProtocolError as exc:
            reason = TerminationReason.PROTOCOL_ERROR
            message = str(exc)

        except AgentProviderError as exc:
            reason = TerminationReason.PROVIDER_ERROR
            message = str(exc)

        except asyncio.CancelledError:
            reason = TerminationReason.CANCELLED
            message = "Agent execution task cancelled"
            raise

        except Exception as exc:
            logger.exception("Unexpected agent execution error")
            reason = TerminationReason.INTERNAL_ERROR
            message = f"Unexpected execution error: {type(exc).__name__}"

        finally:
            try:
                await asyncio.wait_for(self.provider.close(), timeout=5)
            except Exception:
                logger.exception("Agent provider cleanup failed")

            try:
                await self._audit(
                    "agent_execution_finished",
                    {
                        "reason": reason.value,
                        "message": message,
                        "stats": asdict(self.budget.stats),
                        "elapsed_seconds": round(self.budget.elapsed_seconds, 3),
                        "verified_success": False,
                    },
                )
            except Exception:
                logger.exception("Failed to persist terminal audit event")
                reason = TerminationReason.INTERNAL_ERROR
                message = "Terminal audit persistence failed"

        return ExecutionOutcome(
            reason=reason,
            message=message,
            stats=replace(self.budget.stats),
            elapsed_seconds=round(self.budget.elapsed_seconds, 3),
        )
