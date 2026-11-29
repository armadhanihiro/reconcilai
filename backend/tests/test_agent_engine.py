"""Deterministic tests for autonomous agent orchestration."""

from unittest.mock import AsyncMock

import pytest

from app.agent.contracts import (
    AgentDecision,
    AgentProviderError,
    AgentToolCall,
    TokenUsage,
)
from app.agent.engine import AutonomousAgentEngine
from app.agent.runtime import ExecutionLimits, TerminationReason
from app.tools.contracts import ToolContext
from app.tools.factory import create_agent_registry


@pytest.fixture
def provider():
    """Mock provider for deterministic orchestration tests."""
    mock = AsyncMock()
    mock.start.return_value = AgentDecision(text="Investigation completed")
    mock.respond.return_value = AgentDecision(text="Investigation completed")

    return mock


@pytest.fixture
def context():
    return ToolContext(run_id="test-run", incident_id="test-incident")


@pytest.fixture
def audit_mock(monkeypatch):
    mock = AsyncMock()
    monkeypatch.setattr("app.agent.engine.record_event", mock)

    async def record_tool_request(engine, payload):
        await engine._audit("agent_tool_requested", payload)

    monkeypatch.setattr(
        AutonomousAgentEngine, "_record_tool_request", record_tool_request
    )

    return mock


def make_engine(provider, context, limits=None):
    return AutonomousAgentEngine(
        provider=provider,
        registry=create_agent_registry(),
        context=context,
        limits=limits,
    )


@pytest.mark.asyncio
async def test_terminal_decision_requires_verification(
    isolated_database, provider, context, audit_mock
):
    engine = make_engine(provider, context)
    outcome = await engine.run()
    assert outcome.reason == TerminationReason.VERIFICATION_REQUIRED
    assert not outcome.succeeded
    assert outcome.stats.decisions == 1
    assert outcome.stats.tool_calls == 0
    provider.close.assert_awaited_once()


@pytest.mark.asyncio
async def test_adaptive_tool_execution(
    isolated_database, provider, context, audit_mock
):
    provider.start.return_value = AgentDecision(
        tool_calls=(AgentToolCall(name="inspect_system", arguments={}),)
    )
    provider.respond.side_effect = [
        AgentDecision(tool_calls=(AgentToolCall(name="inspect_worker", arguments={}),)),
        AgentDecision(text="Investigation completed"),
    ]
    engine = make_engine(provider, context)
    outcome = await engine.run()
    assert outcome.reason == TerminationReason.VERIFICATION_REQUIRED
    assert outcome.stats.decisions == 3
    assert outcome.stats.tool_calls == 2
    assert outcome.stats.successful_tools == 2
    assert provider.respond.await_count == 2

    first_results = provider.respond.await_args_list[0].args[0]
    second_results = provider.respond.await_args_list[1].args[0]
    assert first_results[0].tool == "inspect_system"
    assert second_results[0].tool == "inspect_worker"


@pytest.mark.asyncio
async def test_unknown_tool_returns_structured_error(
    isolated_database, provider, context, audit_mock
):
    provider.start.return_value = AgentDecision(
        tool_calls=(AgentToolCall(name="nonexistent_tool", arguments={}),)
    )
    engine = make_engine(provider, context)
    outcome = await engine.run()
    assert outcome.stats.tool_calls == 1
    assert outcome.stats.failed_tools == 1

    results = provider.respond.await_args.args[0]
    assert not results[0].success
    assert results[0].error_code == "UNKNOWN_TOOL"


@pytest.mark.asyncio
async def test_oversized_tool_batch_rejected(
    isolated_database, provider, context, audit_mock
):
    provider.start.return_value = AgentDecision(
        tool_calls=(
            AgentToolCall("inspect_system", {}),
            AgentToolCall("inspect_worker", {}),
        )
    )
    engine = make_engine(provider, context, ExecutionLimits(max_steps=1))
    outcome = await engine.run()
    assert outcome.reason == TerminationReason.STEP_BUDGET_EXHAUSTED
    assert outcome.stats.tool_calls == 0

    provider.respond.assert_not_awaited()


@pytest.mark.asyncio
async def test_recovery_budget_rejected_before_execution(
    isolated_database, provider, context, audit_mock
):
    provider.start.return_value = AgentDecision(
        tool_calls=(
            AgentToolCall(
                name="restart_worker",
                arguments={
                    "reason": "Worker appears disabled",
                },
            ),
        )
    )

    engine = make_engine(provider, context, ExecutionLimits(max_recovery_actions=0))
    outcome = await engine.run()
    assert outcome.reason == TerminationReason.RECOVERY_BUDGET_EXHAUSTED
    assert outcome.stats.tool_calls == 0
    assert outcome.stats.recovery_attempts == 0


@pytest.mark.asyncio
async def test_token_usage_is_accumulated(
    isolated_database, provider, context, audit_mock
):
    provider.start.return_value = AgentDecision(
        tool_calls=(AgentToolCall("inspect_system", {}),),
        usage=TokenUsage(
            input_tokens=100,
            output_tokens=20,
            thinking_tokens=10,
            total_tokens=130,
        ),
    )

    provider.respond.return_value = AgentDecision(
        text="Completed investigation",
        usage=TokenUsage(
            input_tokens=200,
            output_tokens=30,
            thinking_tokens=10,
            total_tokens=240,
        ),
    )

    engine = make_engine(provider, context)
    outcome = await engine.run()
    assert outcome.reason == TerminationReason.VERIFICATION_REQUIRED
    assert outcome.stats.input_tokens == 300
    assert outcome.stats.output_tokens == 50
    assert outcome.stats.thinking_tokens == 20
    assert outcome.stats.total_tokens == 370


@pytest.mark.asyncio
async def test_provider_failure_terminates_safely(
    isolated_database, provider, context, audit_mock
):
    provider.start.side_effect = AgentProviderError("Provider unavailable")
    engine = make_engine(provider, context)
    outcome = await engine.run()
    assert outcome.reason == TerminationReason.PROVIDER_ERROR
    assert not outcome.succeeded
    assert outcome.stats.tool_calls == 0

    provider.close.assert_awaited_once()


@pytest.mark.asyncio
async def test_empty_decision_is_protocol_error(
    isolated_database, provider, context, audit_mock
):
    provider.start.return_value = AgentDecision()
    engine = make_engine(provider, context)
    outcome = await engine.run()
    assert outcome.reason == TerminationReason.PROTOCOL_ERROR


@pytest.mark.asyncio
async def test_engine_cannot_be_reused(
    isolated_database, provider, context, audit_mock
):
    engine = make_engine(provider, context)
    await engine.run()

    with pytest.raises(RuntimeError):
        await engine.run()


@pytest.mark.asyncio
async def test_audit_contains_execution_trace(
    isolated_database, provider, context, audit_mock
):
    provider.start.return_value = AgentDecision(
        tool_calls=(AgentToolCall("inspect_system", {}),),
    )
    engine = make_engine(provider, context)

    await engine.run()
    event_types = [call.kwargs["event_type"] for call in audit_mock.await_args_list]

    assert event_types == [
        "agent_execution_started",
        "agent_decision",
        "agent_tool_requested",
        "agent_tool_completed",
        "agent_decision",
        "agent_execution_finished",
    ]


@pytest.mark.asyncio
async def test_model_cannot_claim_verified_success(
    isolated_database, provider, context, audit_mock
):
    provider.start.return_value = AgentDecision(
        text="All transactions recovered successfully."
    )
    engine = make_engine(provider, context)
    outcome = await engine.run()
    assert outcome.reason == TerminationReason.VERIFICATION_REQUIRED
    assert not outcome.succeeded
