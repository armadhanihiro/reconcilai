"""Tests for configurable generation cost estimation."""

import pytest

from app.agent.cost import ModelPricing, estimate_generation_cost, get_model_pricing
from app.config import settings


@pytest.fixture
def configured_pricing(monkeypatch):
    monkeypatch.setattr(
        settings,
        "gemini_model_pricing",
        {
            "test-model": {
                "input_per_million": 0.25,
                "output_per_million": 1.50,
            },
            "fallback-model": {
                "input_per_million": 0.10,
                "output_per_million": 0.40,
            },
        },
    )


def test_known_model_pricing(configured_pricing):
    pricing = get_model_pricing("test-model")
    assert pricing is not None
    assert pricing.input_per_million == 0.25
    assert pricing.output_per_million == 1.50


def test_unknown_model_returns_none(configured_pricing):
    assert estimate_generation_cost("unknown-model", 100, 100) is None


def test_missing_model_returns_none(configured_pricing):
    assert estimate_generation_cost(None, 100, 100) is None


def test_input_and_output_cost(configured_pricing):
    result = estimate_generation_cost(
        "test-model", input_tokens=1_000_000, output_tokens=1_000_000
    )
    assert result == pytest.approx(1.75)


def test_thinking_tokens_are_included(configured_pricing):
    result = estimate_generation_cost(
        "test-model", input_tokens=15_000, output_tokens=2_000, thinking_tokens=1_000
    )
    assert result == pytest.approx(0.00825)


def test_fallback_uses_own_pricing(configured_pricing):
    result = estimate_generation_cost(
        "fallback-model", input_tokens=1_000_000, output_tokens=1_000_000
    )
    assert result == pytest.approx(0.50)


def test_zero_tokens_have_zero_cost(configured_pricing):
    assert estimate_generation_cost("test-model", 0, 0) == 0.0


@pytest.mark.parametrize("invalid_rate", [-1.0, float("inf"), float("nan")])
def test_invalid_pricing_rejected(invalid_rate):
    with pytest.raises(ValueError):
        ModelPricing(input_per_million=invalid_rate, output_per_million=1.0)


@pytest.mark.parametrize("invalid_count", [-1, True, 1.5])
def test_invalid_token_count_rejected(configured_pricing, invalid_count):
    with pytest.raises(ValueError):
        estimate_generation_cost("test-model", invalid_count, 100)


def test_incomplete_pricing_returns_none(monkeypatch):
    monkeypatch.setattr(
        settings,
        "gemini_model_pricing",
        {
            "broken-model": {
                "input_per_million": 0.25,
            },
        },
    )
    assert get_model_pricing("broken-model") is None
