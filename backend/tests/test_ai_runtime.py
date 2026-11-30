import asyncio

import pytest

from app.ai_runtime import AICallBudget, estimate_provider_cost, summarize_traces
from app.providers import bound_prompt, ProviderResult
from app.orchestrator import OrbitOrchestrator
from app.schemas import MarketCandidate


def test_ai_budget_enforces_maximum_and_reports_remaining():
    budget = AICallBudget(maximum=2)
    assert budget.remaining == 2
    assert budget.reserve() is True
    assert budget.remaining == 1
    assert budget.reserve() is True
    assert budget.reserve() is False
    assert budget.remaining == 0


def test_zero_ai_budget_never_reserves():
    budget = AICallBudget(maximum=0)
    assert budget.reserve() is False
    assert budget.used == 0


def test_prompt_is_bounded_to_configured_limit(monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "ai_max_prompt_chars", 1000)
    result = bound_prompt("x" * 1500)
    assert len(result) == 1000
    assert result.endswith("limit]")


def test_cost_is_unknown_until_current_provider_rates_are_configured(monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "ai_gemini_input_usd_per_million", 0.0)
    monkeypatch.setattr(settings, "ai_gemini_output_usd_per_million", 0.0)
    assert estimate_provider_cost("google", 1000, 1000) is None


def test_cost_estimate_uses_configured_rates(monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "ai_gemini_input_usd_per_million", 1.0)
    monkeypatch.setattr(settings, "ai_gemini_output_usd_per_million", 2.0)
    assert estimate_provider_cost("google", 1_000_000, 500_000) == pytest.approx(2.0)


def test_trace_summary_aggregates_calls_tokens_and_known_costs():
    summary = summarize_traces([
        {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15, "estimated_cost_usd": 0.01},
        {"input_tokens": 20, "output_tokens": 7, "total_tokens": 27, "estimated_cost_usd": None},
    ], max_calls=3)
    assert summary["agent_calls"] == 2
    assert summary["max_agent_calls"] == 3
    assert summary["input_tokens"] == 30
    assert summary["output_tokens"] == 12
    assert summary["total_tokens"] == 42
    assert summary["estimated_cost_usd"] == pytest.approx(0.01)
    assert summary["cost_estimate_configured"] is True


def test_provider_result_has_stable_usage_schema():
    result = ProviderResult(
        provider="deepseek", model="deepseek-flash", text="{}",
        input_tokens=5, output_tokens=8, total_tokens=13, duration_ms=120,
        request_id="request-1",
    )
    assert result.provider == "deepseek"
    assert result.total_tokens == result.input_tokens + result.output_tokens
    assert result.duration_ms == 120


def test_orchestrator_refuses_to_call_models_without_gemini_key(monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "gemini_api_key", "")
    monkeypatch.setattr(settings, "deepseek_api_key", "")
    monkeypatch.setattr(settings, "anthropic_api_key", "")
    candidate = MarketCandidate(
        symbol="BTCUSDT", last_price=100.0, change_pct=1.0,
        quote_volume=10_000_000, score=1.0,
    )
    result = asyncio.run(OrbitOrchestrator().run_cycle([candidate]))
    assert result["status"] == "blocked"
    assert result["tool_proposal"] is None
    assert result["agent_traces"] == []
    assert result["ai_usage"]["agent_calls"] == 0
