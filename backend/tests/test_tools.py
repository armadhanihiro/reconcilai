"""Tests for tool discovery, validation and permission boundaries."""

import pytest

from app.tools.contracts import (
    EmptyArguments,
    ToolCategory,
    ToolContext,
    ToolDefinition,
)
from app.tools.inspection import create_inspection_registry
from app.tools.registry import ToolRegistry

CONTEXT = ToolContext(run_id="test-run", incident_id="test-incident")


async def dummy_handler(_arguments, _context):
    return {"executed": True}


def test_inspection_tool_registration():
    registry = create_inspection_registry()
    names = {tool.name for tool in registry.list_tools()}

    assert names == {
        "inspect_system",
        "inspect_worker",
        "inspect_queue",
        "inspect_order",
        "inspect_transaction",
        "read_logs",
    }


def test_duplicate_tool_registration():
    registry = create_inspection_registry()
    definition = registry.get("inspect_system")
    assert definition is not None

    with pytest.raises(ValueError):
        registry.register(definition)


def test_function_declarations():
    registry = create_inspection_registry()
    declarations = registry.get_function_declarations()

    assert len(declarations) == 6
    order_tool = next(
        declaration
        for declaration in declarations
        if declaration["name"] == "inspect_order"
    )
    assert "order_id" in order_tool["parameters"]["required"]


@pytest.mark.asyncio
async def test_unknown_tool_rejected():
    registry = create_inspection_registry()
    result = await registry.execute("delete_transactions", {}, CONTEXT)

    assert result.success is False
    assert result.error_code == "UNKNOWN_TOOL"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "name,arguments",
    [
        ("inspect_system", {"override": True}),
        ("inspect_queue", {"limit": 1000}),
        ("inspect_queue", {"limit": -1}),
        ("inspect_queue", {"limit": "10"}),
        ("inspect_order", {"order_id": "invalid"}),
        ("inspect_order", {}),
        ("read_logs", {"limit": 0}),
        ("read_logs", {"run_id": "forged"}),
    ],
)
async def test_invalid_arguments_rejected(name, arguments):
    registry = create_inspection_registry()
    result = await registry.execute(name, arguments, CONTEXT)

    assert result.success is False
    assert result.error_code == "INVALID_ARGUMENTS"


@pytest.mark.asyncio
async def test_valid_inspection_execution():
    registry = ToolRegistry()
    registry.register(
        ToolDefinition(
            name="inspect_system",
            description="Test read-only execution",
            category=ToolCategory.INSPECTION,
            arguments_model=EmptyArguments,
            handler=dummy_handler,
        )
    )

    result = await registry.execute("inspect_system", {}, CONTEXT)
    assert result.success is True
    assert result.data["executed"] is True


@pytest.mark.asyncio
async def test_recovery_requires_policy():
    registry = ToolRegistry()
    registry.register(
        ToolDefinition(
            name="test_recovery",
            description="Test recovery execution",
            category=ToolCategory.RECOVERY,
            arguments_model=EmptyArguments,
            handler=dummy_handler,
        )
    )

    result = await registry.execute("test_recovery", {}, CONTEXT)
    assert result.success is False
    assert result.error_code == "POLICY_REQUIRED"
    assert result.data == {}


@pytest.mark.asyncio
async def test_unapproved_inspection_rejected():
    registry = ToolRegistry()
    registry.register(
        ToolDefinition(
            name="test_inspection",
            description="Unapproved inspection tool",
            category=ToolCategory.INSPECTION,
            arguments_model=EmptyArguments,
            handler=dummy_handler,
        )
    )

    result = await registry.execute("test_inspection", {}, CONTEXT)
    assert result.success is False
    assert result.error_code == "POLICY_REQUIRED"
