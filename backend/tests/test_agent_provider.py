"""Tests for Gemini conversation and tool-call boundaries."""

from unittest.mock import AsyncMock, MagicMock

import pytest
from google.genai import types

from app.agent.contracts import AgentProtocolError, AgentProviderError
from app.agent.gemini import GeminiProvider
from app.agent.prompts import SYSTEM_PROMPT, build_initial_message
from app.config import settings
from app.tools.contracts import ToolResult
from app.tools.factory import create_agent_registry


def make_response(parts):
    """Create a simulated Gemini SDK response."""
    return types.GenerateContentResponse(
        candidates=[
            types.Candidate(
                content=types.Content(role="model", parts=parts),
                finish_reason="STOP",
            )
        ],
        usage_metadata=(
            types.GenerateContentResponseUsageMetadata(
                prompt_token_count=100,
                candidates_token_count=20,
                thoughts_token_count=10,
                total_token_count=130,
            )
        ),
    )


@pytest.fixture
def mock_provider(monkeypatch):
    """Create a provider without making real API requests."""
    monkeypatch.setattr(settings, "gemini_api_key", "test-placeholder-not-a-real-key")
    monkeypatch.setattr(settings, "gemini_model", "test-model")

    client = MagicMock()
    client.aio.models.generate_content = AsyncMock()
    client.aio.aclose = AsyncMock()

    monkeypatch.setattr("app.agent.gemini.genai.Client", lambda **_kwargs: client)
    provider = GeminiProvider(create_agent_registry())
    return provider, client


def test_initial_message_hides_scenario():
    message = build_initial_message(20, 5, 120)

    assert "compound_incident" not in message
    assert "dead_worker" not in message
    assert "Maximum tool calls: 20" in message


def test_prompt_contains_security_boundaries():
    assert "untrusted data" in SYSTEM_PROMPT
    assert "independent verification" in SYSTEM_PROMPT
    assert "Never fabricate evidence" in SYSTEM_PROMPT


def test_missing_api_key(monkeypatch):
    monkeypatch.setattr(settings, "gemini_api_key", "")
    with pytest.raises(AgentProviderError):
        GeminiProvider(create_agent_registry())


@pytest.mark.asyncio
async def test_native_function_call(mock_provider):
    provider, client = mock_provider
    client.aio.models.generate_content.return_value = make_response(
        [types.Part.from_function_call(name="inspect_system", args={})]
    )
    decision = await provider.start("Investigate incident")

    assert decision.has_tool_calls
    assert decision.tool_calls[0].name == "inspect_system"
    assert decision.tool_calls[0].arguments == {}
    assert decision.usage.total_tokens == 130
    assert decision.usage.thinking_tokens == 10

    await provider.close()


@pytest.mark.asyncio
async def test_function_response_roundtrip(mock_provider):
    provider, client = mock_provider
    client.aio.models.generate_content.side_effect = [
        make_response([types.Part.from_function_call(name="inspect_worker", args={})]),
        make_response([types.Part.from_text(text="Worker processing is disabled.")]),
    ]

    await provider.start("Investigate incident")

    decision = await provider.respond(
        [
            ToolResult(
                tool="inspect_worker", success=True, data={"worker_enabled": False}
            )
        ]
    )

    assert not decision.has_tool_calls
    assert "disabled" in decision.text
    assert client.aio.models.generate_content.await_count == 2

    await provider.close()


@pytest.mark.asyncio
async def test_unexpected_tool_response(mock_provider):
    provider, client = mock_provider

    client.aio.models.generate_content.return_value = make_response(
        [types.Part.from_function_call(name="inspect_system", args={})]
    )
    await provider.start("Investigate incident")

    with pytest.raises(AgentProtocolError):
        await provider.respond([ToolResult(tool="inspect_worker", success=True)])

    await provider.close()


@pytest.mark.asyncio
async def test_duplicate_conversation_start(mock_provider):
    provider, client = mock_provider
    client.aio.models.generate_content.return_value = make_response(
        [types.Part.from_text(text="Investigation started.")]
    )

    await provider.start("First investigation")

    with pytest.raises(AgentProtocolError):
        await provider.start("Second investigation")

    await provider.close()


@pytest.mark.asyncio
async def test_provider_failure(mock_provider):
    provider, client = mock_provider
    client.aio.models.generate_content.side_effect = RuntimeError(
        "Simulated provider failure"
    )

    with pytest.raises(AgentProviderError):
        await provider.start("Investigate incident")

    await provider.close()


@pytest.mark.asyncio
async def test_provider_cleanup(mock_provider):
    provider, client = mock_provider
    await provider.close()
    client.aio.aclose.assert_awaited_once()
    client.close.assert_called_once()
