"""Runtime contracts and execution budgets for autonomous agents."""

import time
from dataclasses import dataclass, field
from enum import Enum


class TerminationReason(str, Enum):
    """Explicit reasons for ending an agent execution."""

    VERIFICATION_REQUIRED = "verification_required"
    VERIFICATION_PASSED = "verification_passed"
    VERIFIED_SUCCESS = "verified_success"
    ESCALATED = "escalated"
    KILL_SWITCH = "kill_switch"
    CANCELLED = "cancelled"
    STEP_BUDGET_EXHAUSTED = "step_budget_exhausted"
    RECOVERY_BUDGET_EXHAUSTED = "recovery_budget_exhausted"
    TIMEOUT = "timeout"
    PROVIDER_ERROR = "provider_error"
    PROTOCOL_ERROR = "protocol_error"
    INTERNAL_ERROR = "internal_error"
    ORPHANED_RUN = "orphaned_run"


class ExecutionHalted(RuntimeError):
    """Raised when execution cannot safely continue."""

    def __init__(self, reason: TerminationReason, message: str) -> None:
        super().__init__(message)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class ExecutionLimits:
    """Immutable execution constraints."""

    max_steps: int = 20
    max_recovery_actions: int = 5
    timeout_seconds: float = 120.0

    def __post_init__(self) -> None:
        if self.max_steps <= 0:
            raise ValueError("max_steps must be positive")

        if self.max_recovery_actions < 0:
            raise ValueError("max_recovery_actions cannot be negative")

        if self.timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")


@dataclass(slots=True)
class ExecutionStats:
    """Observable execution counters."""

    decisions: int = 0
    tool_calls: int = 0
    successful_tools: int = 0
    failed_tools: int = 0
    recovery_attempts: int = 0
    successful_recoveries: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    thinking_tokens: int = 0
    total_tokens: int = 0


@dataclass(slots=True)
class ExecutionBudget:
    """Track and enforce bounded execution."""

    limits: ExecutionLimits
    stats: ExecutionStats = field(default_factory=ExecutionStats)
    started_at: float = field(default_factory=time.monotonic)

    @property
    def elapsed_seconds(self) -> float:
        return max(0.0, time.monotonic() - self.started_at)

    @property
    def remaining_seconds(self) -> float:
        return max(0.0, self.limits.timeout_seconds - self.elapsed_seconds)

    @property
    def remaining_steps(self) -> int:
        return max(0, self.limits.max_steps - self.stats.tool_calls)

    @property
    def remaining_recoveries(self) -> int:
        return max(0, self.limits.max_recovery_actions - self.stats.recovery_attempts)

    def check_deadline(self) -> None:
        if self.remaining_seconds <= 0:
            raise ExecutionHalted(
                TerminationReason.TIMEOUT, "Agent execution deadline exceeded"
            )

    def reserve_tool_call(self, *, recovery: bool = False) -> None:
        """Reserve budget before executing a tool."""
        self.check_deadline()

        if self.remaining_steps <= 0:
            raise ExecutionHalted(
                TerminationReason.STEP_BUDGET_EXHAUSTED, "Tool call budget exhausted"
            )

        if recovery and self.remaining_recoveries <= 0:
            raise ExecutionHalted(
                TerminationReason.RECOVERY_BUDGET_EXHAUSTED,
                "Recovery action budget exhausted",
            )

        self.stats.tool_calls += 1

        if recovery:
            self.stats.recovery_attempts += 1

    def record_tool_result(self, *, success: bool, recovery: bool = False) -> None:
        """Record the outcome of an attempted tool call."""
        if success:
            self.stats.successful_tools += 1

            if recovery:
                self.stats.successful_recoveries += 1
        else:
            self.stats.failed_tools += 1


@dataclass(frozen=True, slots=True)
class ExecutionOutcome:
    """Terminal execution result."""

    reason: TerminationReason
    message: str
    stats: ExecutionStats
    elapsed_seconds: float

    @property
    def succeeded(self) -> bool:
        return self.reason == TerminationReason.VERIFIED_SUCCESS
