"""Configurable AI generation cost estimation."""

import math
from dataclasses import dataclass
from decimal import Decimal

from app.config import settings

TOKENS_PER_MILLION = Decimal("1000000")


@dataclass(frozen=True, slots=True)
class ModelPricing:
    """USD pricing per million tokens."""

    input_per_million: float
    output_per_million: float

    def __post_init__(self) -> None:
        for rate in (self.input_per_million, self.output_per_million):
            if not math.isfinite(rate) or rate < 0:
                raise ValueError("Pricing must be finite and non-negative")


def get_model_pricing(model: str | None) -> ModelPricing | None:
    """Retrieve explicitly configured model pricing."""
    if not model:
        return None

    pricing = settings.gemini_model_pricing.get(model)

    if pricing is None:
        return None

    try:
        return ModelPricing(
            input_per_million=pricing["input_per_million"],
            output_per_million=pricing["output_per_million"],
        )
    except (KeyError, TypeError, ValueError):
        return None


def estimate_generation_cost(
    model: str | None, input_tokens: int, output_tokens: int, thinking_tokens: int = 0
) -> float | None:
    """Estimate generation cost in USD."""
    for count in (input_tokens, output_tokens, thinking_tokens):
        if type(count) is not int or count < 0:
            raise ValueError("Token counts must be non-negative integers")

    pricing = get_model_pricing(model)

    if pricing is None:
        return None

    input_cost = (
        Decimal(input_tokens)
        * Decimal(str(pricing.input_per_million))
        / TOKENS_PER_MILLION
    )
    output_cost = (
        Decimal(output_tokens + thinking_tokens)
        * Decimal(str(pricing.output_per_million))
        / TOKENS_PER_MILLION
    )
    return float(input_cost + output_cost)
