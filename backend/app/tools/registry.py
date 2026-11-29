"""Allowlisted registry for agent tool discovery and execution."""

import logging
from typing import Any

from pydantic import ValidationError

from app.tools.contracts import ToolCategory, ToolContext, ToolDefinition, ToolResult

logger = logging.getLogger(__name__)


class ToolRegistry:
    """Register and execute explicitly approved agent tools."""

    def __init__(self) -> None:
        self._tools: dict[str, ToolDefinition] = {}

    def register(self, definition: ToolDefinition) -> None:
        if definition.name in self._tools:
            raise ValueError(f"Tool already registered: {definition.name}")

        self._tools[definition.name] = definition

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

        # Fail closed until the deterministic policy gate exists.
        if definition.category != ToolCategory.INSPECTION:
            return ToolResult(
                tool=name,
                success=False,
                error_code="POLICY_REQUIRED",
                message=(
                    "Non-inspection tools require a deterministic authorization policy"
                ),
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

        except Exception:
            logger.exception("Tool execution failed: %s", name)
            return ToolResult(
                tool=name,
                success=False,
                error_code="EXECUTION_FAILED",
                message="Tool execution failed",
            )
