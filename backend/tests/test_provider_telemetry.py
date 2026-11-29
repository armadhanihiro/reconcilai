"""Tests for provider retry and fallback telemetry."""

import asyncio
from unittest.mock import AsyncMock

import pytest

from app.agent.fallback import ModelRouter
from app.agent.retry import RetryPolicy, execute_with_retry


@pytest.mark.asyncio
async def test_retry_emits_telemetry():
    operation = AsyncMock(side_effect=[TimeoutError(), "success"])
    telemetry = AsyncMock()

    result = await execute_with_retry(
        operation,
        RetryPolicy(max_retries=1, base_delay_seconds=0),
        on_event=telemetry,
    )

    assert result == "success"
    assert operation.await_count == 2

    telemetry.assert_awaited_once_with(
        "provider_retry",
        {
            "retry_number": 1,
            "max_retries": 1,
            "error_type": "TimeoutError",
            "delay_seconds": 0,
        },
    )


@pytest.mark.asyncio
async def test_success_does_not_emit_retry():
    operation = AsyncMock(return_value="success")
    telemetry = AsyncMock()
    result = await execute_with_retry(operation, RetryPolicy(), on_event=telemetry)
    assert result == "success"
    telemetry.assert_not_awaited()


@pytest.mark.asyncio
async def test_permanent_failure_does_not_emit_retry():
    operation = AsyncMock(side_effect=ValueError("Invalid request"))
    telemetry = AsyncMock()

    with pytest.raises(ValueError):
        await execute_with_retry(operation, RetryPolicy(), on_event=telemetry)

    telemetry.assert_not_awaited()
    assert operation.await_count == 1


@pytest.mark.asyncio
async def test_cancellation_does_not_emit_retry():
    operation = AsyncMock(side_effect=asyncio.CancelledError())
    telemetry = AsyncMock()

    with pytest.raises(asyncio.CancelledError):
        await execute_with_retry(operation, RetryPolicy(), on_event=telemetry)

    telemetry.assert_not_awaited()


@pytest.mark.asyncio
async def test_fallback_emits_telemetry():
    operation = AsyncMock(side_effect=[TimeoutError(), "success"])
    telemetry = AsyncMock()

    router = ModelRouter(
        primary_model="primary",
        fallback_model="fallback",
        retry_policy=RetryPolicy(max_retries=0),
        on_event=telemetry,
    )

    result = await router.generate(operation)
    assert result == "success"
    assert router.active_model == "fallback"
    assert router.fallback_used is True
    assert router.model_locked is True

    telemetry.assert_awaited_once_with(
        "provider_fallback",
        {
            "from_model": "primary",
            "to_model": "fallback",
            "error_type": "TimeoutError",
            "model": "primary",
        },
    )


@pytest.mark.asyncio
async def test_retry_telemetry_contains_active_model():
    operation = AsyncMock(side_effect=[TimeoutError(), "success"])
    telemetry = AsyncMock()

    router = ModelRouter(
        primary_model="primary",
        fallback_model="fallback",
        retry_policy=RetryPolicy(max_retries=1, base_delay_seconds=0),
        on_event=telemetry,
    )

    await router.generate(operation)
    event_type, payload = telemetry.await_args.args
    assert event_type == "provider_retry"
    assert payload["model"] == "primary"


@pytest.mark.asyncio
async def test_locked_model_cannot_emit_fallback():
    operation = AsyncMock(side_effect=["success", TimeoutError()])
    telemetry = AsyncMock()
    router = ModelRouter(
        primary_model="primary",
        fallback_model="fallback",
        retry_policy=RetryPolicy(max_retries=0),
        on_event=telemetry,
    )

    await router.generate(operation)

    with pytest.raises(TimeoutError):
        await router.generate(operation)

    assert router.active_model == "primary"
    assert router.fallback_used is False
    telemetry.assert_not_awaited()
