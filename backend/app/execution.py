"""Deterministic paper-fill helpers. Never used for real exchange orders."""
import math


def adverse_fill_price(reference_price: float, side: str, slippage_bps: float) -> float:
    """Apply adverse price slippage once: buys/longs pay more; sells/shorts receive less."""
    if not math.isfinite(reference_price) or reference_price <= 0:
        raise ValueError("Reference price must be finite and positive.")
    if not math.isfinite(slippage_bps) or slippage_bps < 0 or slippage_bps > 10_000:
        raise ValueError("Slippage basis points must be between 0 and 10,000.")
    normalized = side.lower()
    if normalized in {"buy", "long"}:
        fill = reference_price * (1 + slippage_bps / 10_000)
    elif normalized in {"sell", "short"}:
        fill = reference_price * (1 - slippage_bps / 10_000)
    else:
        raise ValueError("Side must be buy/long or sell/short.")
    if not math.isfinite(fill) or fill <= 0:
        raise ValueError("Slippage calculation produced an invalid fill price.")
    return fill
