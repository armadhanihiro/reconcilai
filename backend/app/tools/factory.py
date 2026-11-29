"""Construct the approved agent toolkit."""

from app.tools.inspection import register_inspection_tools
from app.tools.recovery import register_recovery_tools
from app.tools.registry import ToolRegistry


def create_agent_registry() -> ToolRegistry:
    registry = ToolRegistry()
    register_inspection_tools(registry)
    register_recovery_tools(registry)

    return registry
