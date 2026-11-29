"""Safe model selection for initial AI generation."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import TypeVar

from app.agent.retry import RetryPolicy, execute_with_retry, is_retryable_error

logger = logging.getLogger(__name__)

T = TypeVar("T")


class ModelRouter:
    """Allow fallback only before a successful initial generation."""

    def __init__(
        self, primary_model: str, fallback_model: str, retry_policy: RetryPolicy
    ) -> None:
        if not primary_model.strip():
            raise ValueError("Primary model is required")

        self.primary_model = primary_model
        self.fallback_model = fallback_model
        self.retry_policy = retry_policy
        self.active_model = primary_model
        self.fallback_used = False
        self.model_locked = False

    async def generate(self, operation: Callable[[str], Awaitable[T]]) -> T:
        async def request() -> T:
            return await operation(self.active_model)

        try:
            result = await execute_with_retry(request, self.retry_policy)

        except asyncio.CancelledError:
            raise

        except Exception as exc:
            can_fallback = (
                not self.model_locked
                and not self.fallback_used
                and bool(self.fallback_model.strip())
                and self.fallback_model != self.active_model
                and is_retryable_error(exc)
            )

            if not can_fallback:
                raise

            logger.warning(
                "Switching initial generation from %s to %s",
                self.active_model,
                self.fallback_model,
            )

            self.active_model = self.fallback_model
            self.fallback_used = True
            result = await execute_with_retry(request, self.retry_policy)

        self.model_locked = True
        return result
