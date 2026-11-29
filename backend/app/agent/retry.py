"""Bounded retry policy for transient AI provider failures."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TypeVar

logger = logging.getLogger(__name__)
T = TypeVar("T")
TelemetryCallback = Callable[[str, dict], Awaitable[None]]

RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})


def is_retryable_error(error: Exception) -> bool:
    """Identify transient provider errors."""
    if isinstance(error, TimeoutError):
        return True

    status_code = getattr(error, "code", None)

    if status_code is None:
        status_code = getattr(error, "status_code", None)

    return status_code in RETRYABLE_STATUS_CODES


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    max_retries: int = 2
    base_delay_seconds: float = 1.0
    backoff_multiplier: float = 2.0

    def __post_init__(self) -> None:
        if self.max_retries < 0:
            raise ValueError("max_retries cannot be negative")

        if self.base_delay_seconds < 0:
            raise ValueError("Retry delay cannot be negative")

        if self.backoff_multiplier < 1:
            raise ValueError("Backoff multiplier must be >= 1")

    def delay_for(self, retry_index: int) -> float:
        return self.base_delay_seconds * self.backoff_multiplier**retry_index


async def execute_with_retry(
    operation: Callable[[], Awaitable[T]],
    policy: RetryPolicy,
    *,
    on_event: TelemetryCallback | None = None,
) -> T:
    """Retry transient generation failures, never tool mutations."""
    for attempt in range(policy.max_retries + 1):
        try:
            return await operation()

        except asyncio.CancelledError:
            raise

        except Exception as exc:
            exhausted = attempt >= policy.max_retries

            if exhausted or not is_retryable_error(exc):
                raise

            delay = policy.delay_for(attempt)
            logger.warning(
                "Transient provider failure: %s; retry %d/%d in %.2fs",
                type(exc).__name__,
                attempt + 1,
                policy.max_retries,
                delay,
            )

            if on_event is not None:
                await on_event(
                    "provider_retry",
                    {
                        "retry_number": attempt + 1,
                        "max_retries": policy.max_retries,
                        "error_type": type(exc).__name__,
                        "delay_seconds": delay,
                    },
                )

            await asyncio.sleep(delay)

    raise RuntimeError("Retry execution reached an invalid state")
