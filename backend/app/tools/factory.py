"""Construct the approved agent toolkit."""

from app.tools.inspection import register_inspection_tools
from app.tools.recovery import register_recovery_tools
from app.tools.registry import ToolRegistry
from app.tools.verification import register_verification_tools


def create_agent_registry() -> ToolRegistry:
    registry = ToolRegistry()
    register_inspection_tools(registry)
    register_recovery_tools(registry)
    register_verification_tools(registry)
    registry.seal()

    return registry
