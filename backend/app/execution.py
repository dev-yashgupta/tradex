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



def simulate_depth_fill(
    levels: list[list[float]] | list[tuple[float, float]],
    quantity: float,
    side: str,
    *,
    max_impact_bps: float = 10.0,
    depth_age_seconds: float = 0.0,
    latency_ms: float = 100.0,
    max_depth_age_seconds: float = 2.0,
    extra_slippage_bps: float = 0.0,
) -> dict:
    """Walk a captured partial order book for a conservative paper market fill.

    The function never sends orders. It reports partial liquidity rather than
    pretending the requested quantity was fully executed. Latency is represented
    as an age budget against the captured book; it is not a claim to replay exchange
    queue priority or predict price movement during that delay.
    """
    import math

    if side not in {"buy", "sell"}:
        raise ValueError("Side must be buy or sell.")
    numeric = (quantity, max_impact_bps, depth_age_seconds, latency_ms,
               max_depth_age_seconds, extra_slippage_bps)
    if any(not math.isfinite(float(x)) for x in numeric):
        raise ValueError("Depth fill inputs must be finite.")
    if quantity <= 0 or max_impact_bps < 0 or depth_age_seconds < 0:
        raise ValueError("Invalid quantity, impact limit or depth age.")
    if latency_ms < 0 or max_depth_age_seconds <= 0 or extra_slippage_bps < 0:
        raise ValueError("Invalid latency, depth-age limit or extra slippage.")
    effective_age = depth_age_seconds + latency_ms / 1000.0
    if effective_age > max_depth_age_seconds:
        return {"status": "rejected", "reason": "order_book_too_old_after_latency",
                "requested_quantity": quantity, "filled_quantity": 0.0,
                "average_price": None, "impact_bps": None,
                "effective_depth_age_seconds": effective_age}

    parsed = []
    for level in levels:
        if not isinstance(level, (list, tuple)) or len(level) < 2:
            continue
        price, available = float(level[0]), float(level[1])
        if not math.isfinite(price) or not math.isfinite(available) or price <= 0 or available < 0:
            continue
        if available > 0:
            parsed.append((price, available))
    if not parsed:
        return {"status": "rejected", "reason": "no_valid_depth_levels",
                "requested_quantity": quantity, "filled_quantity": 0.0,
                "average_price": None, "impact_bps": None,
                "effective_depth_age_seconds": effective_age}

    parsed.sort(key=lambda x: x[0], reverse=(side == "sell"))
    best_price = parsed[0][0]
    remaining = quantity
    filled = 0.0
    quote_value = 0.0
    for price, available in parsed:
        impact = ((price / best_price) - 1) * 10_000 if side == "buy" else ((best_price / price) - 1) * 10_000
        if impact > max_impact_bps:
            break
        take = min(remaining, available)
        filled += take
        quote_value += take * price
        remaining -= take
        if remaining <= max(quantity * 1e-12, 1e-12):
            remaining = 0.0
            break

    if filled <= 0:
        return {"status": "rejected", "reason": "impact_limit_or_insufficient_depth",
                "requested_quantity": quantity, "filled_quantity": 0.0,
                "average_price": None, "impact_bps": None,
                "effective_depth_age_seconds": effective_age}

    average = quote_value / filled
    impact_bps = ((average / best_price) - 1) * 10_000 if side == "buy" else ((best_price / average) - 1) * 10_000
    fill_price = adverse_fill_price(average, side, extra_slippage_bps)
    status = "filled" if remaining == 0 else "partial"
    return {
        "status": status,
        "reason": None if status == "filled" else "available_depth_below_requested_quantity_or_impact_cap",
        "requested_quantity": quantity,
        "filled_quantity": filled,
        "unfilled_quantity": remaining,
        "average_book_price": average,
        "fill_price": fill_price,
        "top_of_book_price": best_price,
        "quote_notional": quote_value,
        "impact_bps": impact_bps,
        "extra_slippage_bps": extra_slippage_bps,
        "effective_depth_age_seconds": effective_age,
        "latency_ms_assumption": latency_ms,
    }
