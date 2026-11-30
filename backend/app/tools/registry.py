"""Allowlisted registry for agent tool discovery and execution."""

import logging
from typing import Any

from pydantic import ValidationError

from app.database.audit import record_event
from app.safety.policy import ALLOWED_RECOVERY_ACTIONS, PolicyViolation
from app.tools.contracts import ToolCategory, ToolContext, ToolDefinition, ToolResult

logger = logging.getLogger(__name__)
ALLOWED_INSPECTION_TOOLS = frozenset(
    {
        "inspect_system",
        "inspect_worker",
        "inspect_queue",
        "inspect_order",
        "inspect_transaction",
        "read_logs",
    }
)


class ToolRegistry:
    """Register and execute explicitly approved agent tools."""

    def __init__(self) -> None:
        self._tools: dict[str, ToolDefinition] = {}
        self._sealed = False

    def register(self, definition: ToolDefinition) -> None:
        if self._sealed:
            raise RuntimeError("Agent tool registry is sealed")

        if definition.name in self._tools:
            raise ValueError(f"Tool already registered: {definition.name}")

        self._tools[definition.name] = definition

    def seal(self) -> None:
        """Prevent runtime registration of additional tools."""
        self._sealed = True

    @property
    def is_sealed(self) -> bool:
        return self._sealed

    def get(self, name: str) -> ToolDefinition | None:
        return self._tools.get(name)

    def list_tools(self) -> list[ToolDefinition]:
        return list(self._tools.values())

    def get_function_declarations(self) -> list[dict]:
        """Export provider-neutral function calling declarations."""
        declarations = []

        for definition in self._tools.values():
            schema = definition.arguments_model.model_json_schema()
            declarations.append(
                {
                    "name": definition.name,
                    "description": definition.description,
                    "parameters": {
                        "type": "object",
                        "properties": schema.get("properties", {}),
                        "required": schema.get("required", []),
                    },
                }
            )

        return declarations

    async def execute(
        self, name: str, arguments: dict[str, Any], context: ToolContext
    ) -> ToolResult:
        definition = self.get(name)

        if definition is None:
            return ToolResult(
                tool=name,
                success=False,
                error_code="UNKNOWN_TOOL",
                message="Requested tool is not registered",
            )

        # Only explicitly approved tool categories may execute.
        approved = (
            (
                definition.category == ToolCategory.INSPECTION
                and name in ALLOWED_INSPECTION_TOOLS
            )
            or (
                definition.category == ToolCategory.RECOVERY
                and name in ALLOWED_RECOVERY_ACTIONS
            )
            or (
                definition.category == ToolCategory.VERIFICATION
                and name == "request_verification"
            )
        )

        if not approved:
            return ToolResult(
                tool=name,
                success=False,
                error_code="POLICY_REQUIRED",
                message="Tool has no approved execution policy",
            )

        try:
            validated = definition.arguments_model.model_validate(arguments)
        except ValidationError:
            return ToolResult(
                tool=name,
                success=False,
                error_code="INVALID_ARGUMENTS",
                message="Tool arguments failed validation",
            )

        try:
            data = await definition.handler(validated, context)
            return ToolResult(tool=name, success=True, data=data)

        except PolicyViolation as exc:
            try:
                await record_event(
                    "recovery_rejected",
                    {
                        "action": name,
                        "incident_id": context.incident_id,
                        "error_code": exc.code,
                        "message": str(exc),
                    },
                    run_id=context.run_id,
                )
            except Exception:
                logger.exception("Unable to persist policy rejection")

            return ToolResult(
                tool=name, success=False, error_code=exc.code, message=str(exc)
            )

        except Exception:
            logger.exception("Tool execution failed: %s", name)
            return ToolResult(
                tool=name,
                success=False,
                error_code="EXECUTION_FAILED",
                message="Tool execution failed",
            )
