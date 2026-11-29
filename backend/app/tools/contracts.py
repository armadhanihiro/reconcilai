"""Typed contracts for bounded agent tool execution."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import Enum
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator


class ToolCategory(str, Enum):
    """Tool permission categories."""

    INSPECTION = "inspection"
    RECOVERY = "recovery"
    VERIFICATION = "verification"


class ToolArguments(BaseModel):
    """Base model for strictly validated tool arguments."""

    model_config = ConfigDict(extra="forbid", strict=True)


class EmptyArguments(ToolArguments):
    """Arguments for tools that require no input."""


class OrderArguments(ToolArguments):
    """Arguments for inspecting a specific order."""

    order_id: str = Field(
        min_length=36,
        max_length=36,
        pattern=(
            r"^[0-9a-fA-F]{8}-"
            r"[0-9a-fA-F]{4}-"
            r"[0-9a-fA-F]{4}-"
            r"[0-9a-fA-F]{4}-"
            r"[0-9a-fA-F]{12}$"
        ),
    )


class QueueArguments(ToolArguments):
    """Bounded queue inspection arguments."""

    limit: int = Field(default=20, ge=1, le=100)


class LogArguments(ToolArguments):
    """Bounded audit log inspection arguments."""

    limit: int = Field(default=30, ge=1, le=100)


JobIdentifier = Annotated[
    str,
    StringConstraints(
        min_length=36,
        max_length=36,
        pattern=(
            r"^[0-9a-fA-F]{8}-"
            r"[0-9a-fA-F]{4}-"
            r"[0-9a-fA-F]{4}-"
            r"[0-9a-fA-F]{4}-"
            r"[0-9a-fA-F]{12}$"
        ),
    ),
]


class RecoveryArguments(ToolArguments):
    """Bounded recovery request with an explicit justification."""

    reason: str = Field(min_length=10, max_length=500)


class BatchJobArguments(RecoveryArguments):
    """Explicit, bounded list of recovery targets."""

    job_ids: list[JobIdentifier] = Field(min_length=1, max_length=100)

    @field_validator("job_ids")
    @classmethod
    def reject_duplicate_ids(cls, value: list[str]) -> list[str]:
        if len(value) != len(set(value)):
            raise ValueError("Duplicate job IDs are not allowed")

        return value


@dataclass(frozen=True, slots=True)
class ToolContext:
    """Trusted execution context supplied by the application."""

    run_id: str
    incident_id: str


class ToolResult(BaseModel):
    """Structured tool execution outcome."""

    tool: str
    success: bool
    data: dict[str, Any] = Field(default_factory=dict)
    error_code: str | None = None
    message: str | None = None


ToolHandler = Callable[
    [BaseModel, ToolContext],
    Awaitable[dict[str, Any]],
]


@dataclass(frozen=True, slots=True)
class ToolDefinition:
    """Registered tool metadata and execution handler."""

    name: str
    description: str
    category: ToolCategory
    arguments_model: type[ToolArguments]
    handler: ToolHandler
