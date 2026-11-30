"""Small per-cycle AI budgets and auditable provider usage helpers."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.config import settings


@dataclass
class AICallBudget:
    maximum: int
    used: int = 0

    def reserve(self) -> bool:
        if self.used >= max(0, self.maximum):
            return False
        self.used += 1
        return True

    @property
    def remaining(self) -> int:
        return max(0, self.maximum - self.used)


def estimate_provider_cost(provider: str, input_tokens: int | None, output_tokens: int | None) -> float | None:
    """Return a configurable estimate, or None until the operator supplies current rates."""
    if input_tokens is None and output_tokens is None:
        return None
    rates = {
        "google": (settings.ai_gemini_input_usd_per_million, settings.ai_gemini_output_usd_per_million),
        "deepseek": (settings.ai_deepseek_input_usd_per_million, settings.ai_deepseek_output_usd_per_million),
        "anthropic": (settings.ai_anthropic_input_usd_per_million, settings.ai_anthropic_output_usd_per_million),
    }
    input_rate, output_rate = rates.get(provider, (0.0, 0.0))
    if input_rate <= 0 or output_rate <= 0:
        return None
    total = (max(0, input_tokens or 0) * input_rate + max(0, output_tokens or 0) * output_rate) / 1_000_000
    return round(total, 8)


def summarize_traces(traces: list[dict[str, Any]], max_calls: int) -> dict[str, Any]:
    input_tokens = sum(int(x.get("input_tokens") or 0) for x in traces)
    output_tokens = sum(int(x.get("output_tokens") or 0) for x in traces)
    total_tokens = sum(int(x.get("total_tokens") or 0) for x in traces)
    known_costs = [float(x["estimated_cost_usd"]) for x in traces if x.get("estimated_cost_usd") is not None]
    complete = bool(traces) and len(known_costs) == len(traces)
    return {
        "agent_calls": len(traces),
        "max_agent_calls": max_calls,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "total_tokens": total_tokens,
        "estimated_cost_usd": round(sum(known_costs), 8) if complete else None,
        "partial_cost_estimate_usd": round(sum(known_costs), 8) if known_costs and not complete else None,
        "cost_estimate_configured": complete,
        "cost_estimate_partial": bool(known_costs) and not complete,
    }
