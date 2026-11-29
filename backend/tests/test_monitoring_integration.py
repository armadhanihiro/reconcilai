"""Integration tests for agent monitoring and provider telemetry."""

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI
from google.genai import types
from httpx import ASGITransport, AsyncClient

from app.agent.contracts import AgentDecision, AgentToolCall, TokenUsage
from app.agent.engine import AutonomousAgentEngine
from app.agent.manager import AgentRunManager
from app.agent.monitoring import get_run_monitoring
from app.agent.repository import AgentRunConflictError
from app.api.agent import router
from app.config import settings
from app.database.audit import get_events, record_event
from app.scenarios.definitions import ScenarioType
from app.scenarios.simulator import inject_incident
from app.tools.factory import create_agent_registry


def build_manager(provider):
    def engine_factory(context):
        return AutonomousAgentEngine(
            provider=provider, registry=create_agent_registry(), context=context
        )

    return AgentRunManager(engine_factory)


def build_provider():
    provider = AsyncMock()
    provider.active_model = "test-primary"
    provider.fallback_used = False

    return provider


async def prepare_incident():
    return await inject_incident(ScenarioType.COMPOUND_INCIDENT, order_count=10)


def inspection_decision(usage=None):
    return AgentDecision(
        tool_calls=(AgentToolCall(name="inspect_system", arguments={}),),
        usage=usage or TokenUsage(),
    )


def terminal_decision(usage=None):
    return AgentDecision(
        text="Independent verification required.", usage=usage or TokenUsage()
    )


@pytest.mark.asyncio
async def test_live_monitoring_during_generation(isolated_database):
    incident = await prepare_incident()
    provider = build_provider()
    generation_started = asyncio.Event()
    generation_release = asyncio.Event()

    async def start(_message):
        generation_started.set()
        await generation_release.wait()

        return inspection_decision()

    provider.start.side_effect = start
    provider.respond.return_value = terminal_decision()
    manager = build_manager(provider)
    await manager.startup()

    try:
        run = await manager.start_run(incident["incident_id"])
        await asyncio.wait_for(generation_started.wait(), timeout=5)

        monitoring = await get_run_monitoring(run["id"])
        assert monitoring["run"]["status"] == "running"
        assert monitoring["decision_count"] == 0
        assert monitoring["phase"] == "investigating"
        assert monitoring["verified_success"] is False

        generation_release.set()
        await manager.wait_for_run(run["id"], timeout=10)

        monitoring = await get_run_monitoring(run["id"])
        assert monitoring["decision_count"] == 2
        assert monitoring["successful_tools"] == 1
        assert monitoring["current_tool"] is None
        assert monitoring["phase"] == "escalated"

    finally:
        generation_release.set()
        await manager.shutdown()


@pytest.mark.asyncio
async def test_monitoring_cost_aggregation(isolated_database, monkeypatch):
    monkeypatch.setattr(
        settings,
        "gemini_model_pricing",
        {
            "test-primary": {
                "input_per_million": 0.25,
                "output_per_million": 1.50,
            },
        },
    )

    incident = await prepare_incident()
    provider = build_provider()
    provider.start.return_value = inspection_decision(
        TokenUsage(
            input_tokens=1000, output_tokens=200, thinking_tokens=100, total_tokens=1300
        )
    )

    provider.respond.return_value = terminal_decision(
        TokenUsage(
            input_tokens=2000, output_tokens=300, thinking_tokens=200, total_tokens=2500
        )
    )

    manager = build_manager(provider)
    await manager.startup()

    try:
        run = await manager.start_run(incident["incident_id"])
        await manager.wait_for_run(run["id"], timeout=10)

        monitoring = await get_run_monitoring(run["id"])
        assert monitoring["priced_decisions"] == 2
        assert monitoring["unpriced_decisions"] == 0
        assert monitoring["cost_estimation_complete"] is True
        assert monitoring["estimated_cost_usd"] == pytest.approx(0.00195)
        assert monitoring["usage"]["input_tokens"] == 3000
        assert monitoring["usage"]["output_tokens"] == 500
        assert monitoring["usage"]["thinking_tokens"] == 300
        assert monitoring["usage"]["total_tokens"] == 3800

    finally:
        await manager.shutdown()


@pytest.mark.asyncio
async def test_partial_pricing_never_reports_full_cost(isolated_database, monkeypatch):
    monkeypatch.setattr(
        settings,
        "gemini_model_pricing",
        {
            "test-primary": {
                "input_per_million": 0.25,
                "output_per_million": 1.50,
            },
        },
    )

    incident = await prepare_incident()
    provider = build_provider()
    provider.start.return_value = inspection_decision(
        TokenUsage(input_tokens=1000, output_tokens=200, total_tokens=1200)
    )

    async def respond(_results):
        provider.active_model = "unknown-model"
        return terminal_decision(
            TokenUsage(input_tokens=2000, output_tokens=300, total_tokens=2300)
        )

    provider.respond.side_effect = respond
    manager = build_manager(provider)
    await manager.startup()

    try:
        run = await manager.start_run(incident["incident_id"])
        await manager.wait_for_run(run["id"], timeout=10)

        monitoring = await get_run_monitoring(run["id"])
        assert monitoring["priced_decisions"] == 1
        assert monitoring["unpriced_decisions"] == 1
        assert monitoring["cost_estimation_complete"] is False
        assert monitoring["estimated_cost_usd"] is None

    finally:
        await manager.shutdown()


@pytest.mark.asyncio
async def test_persistent_provider_telemetry(isolated_database):
    incident = await prepare_incident()
    provider = build_provider()
    generation_started = asyncio.Event()
    generation_release = asyncio.Event()

    async def start(_message):
        generation_started.set()
        await generation_release.wait()

        return terminal_decision()

    provider.start.side_effect = start
    manager = build_manager(provider)
    await manager.startup()

    try:
        run = await manager.start_run(incident["incident_id"])
        await asyncio.wait_for(generation_started.wait(), timeout=5)
        await record_event(
            event_type="provider_retry",
            payload={
                "incident_id": incident["incident_id"],
                "model": "test-primary",
                "retry_number": 1,
                "max_retries": 2,
                "error_type": "TimeoutError",
                "delay_seconds": 1.0,
            },
            run_id=run["id"],
        )

        monitoring = await get_run_monitoring(run["id"])
        assert monitoring["provider_retries"] == 1
        assert monitoring["phase"] == "provider_retry"
        assert monitoring["last_provider_retry"]["error_type"] == "TimeoutError"

        await record_event(
            event_type="provider_fallback",
            payload={
                "incident_id": incident["incident_id"],
                "from_model": "test-primary",
                "to_model": "test-fallback",
                "error_type": "TimeoutError",
            },
            run_id=run["id"],
        )

        monitoring = await get_run_monitoring(run["id"])
        assert monitoring["phase"] == "provider_fallback"
        assert monitoring["fallback_used"] is True
        assert monitoring["model"] == "test-fallback"

        provider.active_model = "test-fallback"
        provider.fallback_used = True
        generation_release.set()
        await manager.wait_for_run(run["id"], timeout=10)

        monitoring = await get_run_monitoring(run["id"])
        assert monitoring["provider_retries"] == 1
        assert monitoring["fallback_used"] is True
        assert monitoring["model"] == "test-fallback"
        assert monitoring["phase"] == "escalated"

    finally:
        generation_release.set()
        await manager.shutdown()


@pytest.mark.asyncio
async def test_monitoring_http_api(isolated_database):
    incident = await prepare_incident()
    provider = build_provider()
    provider.start.return_value = inspection_decision()
    provider.respond.return_value = terminal_decision()
    manager = build_manager(provider)
    await manager.startup()

    app = FastAPI()
    app.include_router(router)

    try:
        run = await manager.start_run(incident["incident_id"])
        await manager.wait_for_run(run["id"], timeout=10)

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.get(f"/api/agent/runs/{run['id']}/monitoring")
            assert response.status_code == 200

            data = response.json()
            assert data["run"]["id"] == run["id"]
            assert data["decision_count"] == 2
            assert data["successful_tools"] == 1
            assert data["verified_success"] is False
            assert data["phase"] == "escalated"

            missing = await client.get("/api/agent/runs/nonexistent/monitoring")
            assert missing.status_code == 404

    finally:
        await manager.shutdown()


@pytest.mark.asyncio
async def test_concurrent_run_protection(isolated_database):
    incident = await prepare_incident()
    provider = build_provider()
    generation_started = asyncio.Event()
    generation_release = asyncio.Event()

    async def start(_message):
        generation_started.set()
        await generation_release.wait()

        return terminal_decision()

    provider.start.side_effect = start
    manager = build_manager(provider)
    await manager.startup()

    try:
        run = await manager.start_run(incident["incident_id"])
        await asyncio.wait_for(generation_started.wait(), timeout=5)

        with pytest.raises(AgentRunConflictError):
            await manager.start_run(incident["incident_id"])

        assert manager.is_running is True
        assert manager.active_run_id == run["id"]

        generation_release.set()
        completed = await manager.wait_for_run(run["id"], timeout=10)
        assert completed["status"] == "escalated"
        assert manager.is_running is False

        provider.start.assert_awaited_once()

    finally:
        generation_release.set()
        await manager.shutdown()


@pytest.mark.asyncio
async def test_live_monitoring_during_tool_execution(isolated_database, monkeypatch):
    incident = await prepare_incident()
    provider = build_provider()
    provider.start.return_value = inspection_decision()
    provider.respond.return_value = terminal_decision()
    tool_started = asyncio.Event()
    tool_release = asyncio.Event()
    registry = create_agent_registry()
    original_execute = registry.execute

    async def blocking_execute(name, arguments, context):
        tool_started.set()
        await tool_release.wait()

        return await original_execute(name, arguments, context)

    monkeypatch.setattr(registry, "execute", blocking_execute)

    def engine_factory(context):
        return AutonomousAgentEngine(
            provider=provider, registry=registry, context=context
        )

    manager = AgentRunManager(engine_factory)
    await manager.startup()

    try:
        run = await manager.start_run(incident["incident_id"])
        await asyncio.wait_for(tool_started.wait(), timeout=5)

        monitoring = await get_run_monitoring(run["id"])
        assert monitoring["phase"] == "executing_tool"
        assert monitoring["run"]["status"] == "running"
        assert monitoring["run"]["step_count"] == 1

        current_tool = monitoring["current_tool"]
        assert current_tool is not None
        assert current_tool["name"] == "inspect_system"
        assert current_tool["step"] == 1
        assert current_tool["arguments"] == {}
        assert current_tool["recovery"] is False

        tool_release.set()
        await manager.wait_for_run(run["id"], timeout=10)

        monitoring = await get_run_monitoring(run["id"])
        assert monitoring["current_tool"] is None
        assert monitoring["successful_tools"] == 1
        assert monitoring["last_tool"]["name"] == "inspect_system"
        assert monitoring["last_tool"]["success"] is True
        assert monitoring["phase"] == "escalated"

    finally:
        tool_release.set()
        await manager.shutdown()


@pytest.mark.asyncio
async def test_provider_callback_persistence_end_to_end(isolated_database, monkeypatch):
    """Exercise real provider retry, fallback and audit persistence."""
    monkeypatch.setattr(settings, "gemini_api_key", "integration-test-key")
    monkeypatch.setattr(settings, "gemini_model", "test-primary")
    monkeypatch.setattr(settings, "gemini_fallback_model", "test-fallback")
    monkeypatch.setattr(settings, "gemini_max_retries", 1)
    monkeypatch.setattr(settings, "gemini_retry_base_delay_seconds", 0.0)
    monkeypatch.setattr(
        settings,
        "gemini_model_pricing",
        {
            "test-fallback": {
                "input_per_million": 0.25,
                "output_per_million": 1.50,
            },
        },
    )

    inspection_response = types.GenerateContentResponse(
        candidates=[
            types.Candidate(
                content=types.Content(
                    role="model",
                    parts=[
                        types.Part(
                            function_call=types.FunctionCall(
                                name="inspect_system", args={}
                            ),
                        ),
                    ],
                ),
                finish_reason="STOP",
            ),
        ],
        usage_metadata=types.GenerateContentResponseUsageMetadata(
            prompt_token_count=1000,
            candidates_token_count=200,
            thoughts_token_count=100,
            total_token_count=1300,
        ),
    )

    terminal_response = types.GenerateContentResponse(
        candidates=[
            types.Candidate(
                content=types.Content(
                    role="model",
                    parts=[
                        types.Part.from_text(text="Independent verification required."),
                    ],
                ),
                finish_reason="STOP",
            ),
        ],
        usage_metadata=types.GenerateContentResponseUsageMetadata(
            prompt_token_count=2000,
            candidates_token_count=300,
            thoughts_token_count=200,
            total_token_count=2500,
        ),
    )

    sdk_client = MagicMock()
    generate_content = AsyncMock(
        side_effect=[
            TimeoutError(),
            TimeoutError(),
            inspection_response,
            terminal_response,
        ],
    )

    sdk_client.aio.models.generate_content = generate_content
    sdk_client.aio.aclose = AsyncMock()
    client_factory = MagicMock(return_value=sdk_client)
    monkeypatch.setattr("app.agent.gemini.genai.Client", client_factory)
    incident = await prepare_incident()

    # Use the production engine factory and provider callback.
    manager = AgentRunManager()
    await manager.startup()

    try:
        run = await manager.start_run(incident["incident_id"])
        completed = await manager.wait_for_run(run["id"], timeout=15)
        monitoring = await get_run_monitoring(run["id"])
        events = await get_events(run_id=run["id"], limit=1000)

        # Confirm the actual SDK request sequence.
        requested_models = [
            call.kwargs["model"] for call in generate_content.await_args_list
        ]
        assert requested_models == [
            "test-primary",
            "test-primary",
            "test-fallback",
            "test-fallback",
        ]
        assert generate_content.await_count == 4

        # Confirm persistent provider telemetry.
        retry_events = [
            event for event in events if event["event_type"] == "provider_retry"
        ]
        fallback_events = [
            event for event in events if event["event_type"] == "provider_fallback"
        ]
        assert len(retry_events) == 1
        assert len(fallback_events) == 1

        retry = retry_events[0]["payload"]
        fallback = fallback_events[0]["payload"]
        assert retry["model"] == "test-primary"
        assert retry["retry_number"] == 1
        assert retry["error_type"] == "TimeoutError"
        assert fallback["from_model"] == "test-primary"
        assert fallback["to_model"] == "test-fallback"
        assert retry["incident_id"] == incident["incident_id"]
        assert fallback["incident_id"] == incident["incident_id"]
        assert retry_events[0]["id"] < fallback_events[0]["id"]

        # Confirm reconstructed monitoring state.
        assert monitoring["provider_retries"] == 1
        assert monitoring["fallback_used"] is True
        assert monitoring["model"] == "test-fallback"
        assert monitoring["decision_count"] == 2
        assert monitoring["successful_tools"] == 1
        assert monitoring["failed_tools"] == 0
        assert monitoring["usage"]["input_tokens"] == 3000
        assert monitoring["usage"]["output_tokens"] == 500
        assert monitoring["usage"]["thinking_tokens"] == 300
        assert monitoring["usage"]["total_tokens"] == 3800
        assert monitoring["priced_decisions"] == 2
        assert monitoring["unpriced_decisions"] == 0
        assert monitoring["cost_estimation_complete"] is True
        assert monitoring["estimated_cost_usd"] == pytest.approx(0.00195)

        # No success claim without independent verification.
        assert completed["status"] == "escalated"
        assert completed["step_count"] == 1
        assert completed["recovery_count"] == 0
        assert monitoring["verified_success"] is False
        assert monitoring["current_tool"] is None

        # Confirm SDK resources were released.
        sdk_client.aio.aclose.assert_awaited_once()
        sdk_client.close.assert_called_once()

    finally:
        await manager.shutdown()
