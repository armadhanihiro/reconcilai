"""Tests for provider response validation."""

from unittest.mock import AsyncMock, MagicMock

import pytest

from app.agent.contracts import (
    AgentDecision,
    AgentProtocolError,
    AgentToolCall,
    TokenUsage,
    validate_agent_decision,
)
from app.agent.engine import AutonomousAgentEngine
from app.agent.repository import create_agent_run
from app.agent.runtime import TerminationReason
from app.database.audit import get_events
from app.scenarios.definitions import ScenarioType
from app.scenarios.simulator import inject_incident
from app.tools.contracts import ToolContext
from app.tools.factory import create_agent_registry


def test_valid_decision_accepted():
    validate_agent_decision(
        AgentDecision(
            tool_calls=(AgentToolCall("inspect_system", {}),),
            usage=TokenUsage(
                input_tokens=100,
                output_tokens=20,
                total_tokens=120,
            ),
        )
    )


@pytest.mark.parametrize(
    "decision",
    [
        None,
        {},
        MagicMock(),
        AgentDecision(text=None),
        AgentDecision(finish_reason=123),
        AgentDecision(usage=MagicMock()),
        AgentDecision(usage=TokenUsage(input_tokens=-1)),
        AgentDecision(usage=TokenUsage(output_tokens=True)),
        AgentDecision(usage=TokenUsage(total_tokens=1.5)),
        AgentDecision(tool_calls=[]),
        AgentDecision(tool_calls=(MagicMock(),)),
        AgentDecision(tool_calls=(AgentToolCall("", {}),)),
        AgentDecision(tool_calls=(AgentToolCall("inspect_system", []),)),
        AgentDecision(
            tool_calls=(AgentToolCall("inspect_system", {"value": object()}),)
        ),
        AgentDecision(
            tool_calls=(AgentToolCall("inspect_system", {"value": float("nan")}),)
        ),
    ],
)
def test_malformed_decision_rejected(decision):
    with pytest.raises(AgentProtocolError):
        validate_agent_decision(decision)


@pytest.mark.asyncio
async def test_malformed_provider_preserves_terminal_audit(isolated_database):
    incident = await inject_incident(ScenarioType.DEAD_WORKER, order_count=3)
    run = await create_agent_run(incident["incident_id"])
    context = ToolContext(run_id=run["id"], incident_id=incident["incident_id"])
    provider = AsyncMock()
    provider.start.return_value = MagicMock()
    engine = AutonomousAgentEngine(
        provider=provider, registry=create_agent_registry(), context=context
    )
    outcome = await engine.run()
    assert outcome.reason == TerminationReason.PROTOCOL_ERROR
    assert outcome.stats.decisions == 0
    assert outcome.stats.tool_calls == 0
    assert outcome.stats.total_tokens == 0
    assert outcome.succeeded is False

    events = await get_events(run_id=run["id"], limit=100)
    finished = next(
        event for event in events if event["event_type"] == "agent_execution_finished"
    )
    assert finished["payload"]["reason"] == "protocol_error"
    assert finished["payload"]["verified_success"] is False

    provider.respond.assert_not_awaited()
    provider.close.assert_awaited_once()


@pytest.mark.asyncio
async def test_mixed_inspection_recovery_batch_rejected(isolated_database):
    incident = await inject_incident(ScenarioType.DEAD_WORKER, order_count=3)
    run = await create_agent_run(incident["incident_id"])
    context = ToolContext(run_id=run["id"], incident_id=incident["incident_id"])
    provider = AsyncMock()
    provider.start.return_value = AgentDecision(
        tool_calls=(
            AgentToolCall("inspect_worker", {}),
            AgentToolCall(
                "restart_worker",
                {"reason": "Recover disabled worker processing"},
            ),
        )
    )

    engine = AutonomousAgentEngine(
        provider=provider, registry=create_agent_registry(), context=context
    )
    outcome = await engine.run()
    assert outcome.reason == TerminationReason.PROTOCOL_ERROR
    assert outcome.stats.tool_calls == 0
    assert outcome.stats.successful_recoveries == 0
    assert outcome.succeeded is False

    events = await get_events(run_id=run["id"], limit=100)
    event_types = {event["event_type"] for event in events}

    assert "agent_tool_requested" not in event_types
    assert "recovery_applied" not in event_types
    assert "agent_execution_finished" in event_types
    provider.respond.assert_not_awaited()
