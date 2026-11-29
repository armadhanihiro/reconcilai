"""Tests for provider retry and safe model fallback."""

import asyncio
from unittest.mock import AsyncMock

import pytest

from app.agent.fallback import ModelRouter
from app.agent.retry import RetryPolicy, execute_with_retry, is_retryable_error


class FakeProviderError(Exception):
    def __init__(self, code: int):
        self.code = code
        super().__init__(f"Provider error {code}")


@pytest.mark.parametrize("code", [429, 500, 502, 503, 504])
def test_transient_errors_are_retryable(code):
    assert is_retryable_error(FakeProviderError(code))


@pytest.mark.parametrize("code", [400, 401, 403, 404])
def test_permanent_errors_are_not_retryable(code):
    assert not is_retryable_error(FakeProviderError(code))


def test_timeout_is_retryable():
    assert is_retryable_error(TimeoutError())


def test_exponential_backoff():
    policy = RetryPolicy(base_delay_seconds=1, backoff_multiplier=2)
    assert policy.delay_for(0) == 1
    assert policy.delay_for(1) == 2
    assert policy.delay_for(2) == 4


@pytest.mark.asyncio
async def test_retry_recovers_transient_failure():
    operation = AsyncMock(side_effect=[FakeProviderError(503), "success"])
    result = await execute_with_retry(
        operation, RetryPolicy(max_retries=2, base_delay_seconds=0)
    )
    assert result == "success"
    assert operation.await_count == 2


@pytest.mark.asyncio
async def test_retry_budget_is_enforced():
    operation = AsyncMock(side_effect=FakeProviderError(503))

    with pytest.raises(FakeProviderError):
        await execute_with_retry(
            operation, RetryPolicy(max_retries=2, base_delay_seconds=0)
        )

    assert operation.await_count == 3


@pytest.mark.asyncio
async def test_permanent_failure_is_not_retried():
    operation = AsyncMock(side_effect=FakeProviderError(401))

    with pytest.raises(FakeProviderError):
        await execute_with_retry(operation, RetryPolicy(base_delay_seconds=0))

    assert operation.await_count == 1


@pytest.mark.asyncio
async def test_cancellation_is_not_retried():
    operation = AsyncMock(side_effect=asyncio.CancelledError())

    with pytest.raises(asyncio.CancelledError):
        await execute_with_retry(operation, RetryPolicy(base_delay_seconds=0))

    assert operation.await_count == 1


def make_router():
    return ModelRouter(
        primary_model="primary",
        fallback_model="fallback",
        retry_policy=RetryPolicy(max_retries=0, base_delay_seconds=0),
    )


@pytest.mark.asyncio
async def test_primary_model_success():
    router = make_router()
    operation = AsyncMock(return_value="success")
    result = await router.generate(operation)
    assert result == "success"
    assert router.active_model == "primary"
    assert router.model_locked
    assert not router.fallback_used

    operation.assert_awaited_once_with("primary")


@pytest.mark.asyncio
async def test_initial_generation_can_fallback():
    router = make_router()
    operation = AsyncMock(side_effect=[FakeProviderError(503), "fallback success"])
    result = await router.generate(operation)
    assert result == "fallback success"
    assert router.active_model == "fallback"
    assert router.fallback_used
    assert router.model_locked

    models = [call.args[0] for call in operation.await_args_list]
    assert models == ["primary", "fallback"]


@pytest.mark.asyncio
async def test_model_cannot_switch_after_success():
    router = make_router()
    operation = AsyncMock(side_effect=["initial success", FakeProviderError(503)])
    await router.generate(operation)

    with pytest.raises(FakeProviderError):
        await router.generate(operation)

    assert router.active_model == "primary"
    assert not router.fallback_used
    assert operation.await_count == 2


@pytest.mark.asyncio
async def test_authentication_failure_does_not_fallback():
    router = make_router()
    operation = AsyncMock(side_effect=FakeProviderError(401))

    with pytest.raises(FakeProviderError):
        await router.generate(operation)

    assert not router.fallback_used
    assert operation.await_count == 1


@pytest.mark.asyncio
async def test_fallback_failure_propagates():
    router = make_router()
    operation = AsyncMock(side_effect=[FakeProviderError(503), FakeProviderError(503)])

    with pytest.raises(FakeProviderError):
        await router.generate(operation)

    assert router.fallback_used
    assert operation.await_count == 2


@pytest.mark.asyncio
async def test_fallback_model_remains_active():
    router = make_router()
    operation = AsyncMock(
        side_effect=[FakeProviderError(503), "initial success", "next success"]
    )
    await router.generate(operation)

    result = await router.generate(operation)
    assert result == "next success"

    models = [call.args[0] for call in operation.await_args_list]

    assert models == [
        "primary",
        "fallback",
        "fallback",
    ]
