"""Isolated USD-M futures paper simulator.

This uses a deliberately simplified constant maintenance-margin rate. It is not
Binance's tiered liquidation engine and must never be used for live order sizing.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Literal

@dataclass(frozen=True)
class FuturesRisk:
    approved: bool
    reasons: list[str]
    notional: float
    initial_margin: float
    opening_fee: float
    estimated_liquidation_price: float | None
    maintenance_margin_rate: float


def estimate_isolated_liquidation_price(
    side: Literal["long", "short"], entry_price: float, quantity: float,
    isolated_margin: float, maintenance_margin_rate: float = 0.005,
) -> float:
    """Approximate linear-contract isolated liquidation price, excluding tier deductions."""
    if entry_price <= 0 or quantity <= 0 or isolated_margin <= 0:
        raise ValueError("Entry, quantity and isolated margin must be positive.")
    if not 0 < maintenance_margin_rate < 1:
        raise ValueError("Maintenance margin rate must be between 0 and 1.")
    if side == "long":
        price = (entry_price * quantity - isolated_margin) / (quantity * (1 - maintenance_margin_rate))
    elif side == "short":
        price = (entry_price * quantity + isolated_margin) / (quantity * (1 + maintenance_margin_rate))
    else:
        raise ValueError("Side must be long or short.")
    if price <= 0:
        return 0.0
    return price


def validate_futures_paper_proposal(
    *, side: str, entry_price: float, stop_loss: float, take_profit: float,
    quantity: float, leverage: int, available_balance: float, open_positions: int,
    current_exposure: float, equity: float, confidence: float,
    fee_rate: float, max_risk_pct: float, max_exposure_pct: float,
    max_positions: int, min_rr: float, min_confidence: float,
    maintenance_margin_rate: float = 0.005, max_leverage: int = 5,
    current_daily_loss_pct: float = 0.0, max_daily_loss_pct: float = 2.0,
) -> FuturesRisk:
    reasons: list[str] = []
    side = side.lower()
    if side not in {"long", "short"}:
        reasons.append("Futures side must be long or short.")
    if not (entry_price > 0 and stop_loss > 0 and take_profit > 0 and quantity > 0):
        reasons.append("Entry, stop, target and quantity must be positive.")
    if not isinstance(leverage, int) or not 1 <= leverage <= max_leverage:
        reasons.append(f"Leverage must be an integer between 1 and {max_leverage}x.")
    if confidence < min_confidence:
        reasons.append("Agent confidence is below the minimum.")
    if side == "long" and not (stop_loss < entry_price < take_profit):
        reasons.append("Long proposal requires stop < entry < target.")
    if side == "short" and not (take_profit < entry_price < stop_loss):
        reasons.append("Short proposal requires target < entry < stop.")
    risk_per_unit = abs(entry_price - stop_loss)
    reward_per_unit = abs(take_profit - entry_price)
    if risk_per_unit <= 0 or reward_per_unit / risk_per_unit < min_rr:
        reasons.append("Risk/reward is below the configured minimum.")
    if open_positions >= max_positions:
        reasons.append("Maximum open futures paper positions reached.")
    if current_daily_loss_pct >= max_daily_loss_pct:
        reasons.append("Daily loss circuit breaker active; Futures proposals are blocked.")
    notional = entry_price * quantity
    initial_margin = notional / leverage if leverage > 0 else float("inf")
    opening_fee = notional * fee_rate
    risk_budget = available_balance * max_risk_pct / 100
    if quantity * risk_per_unit > risk_budget:
        reasons.append("Position loss at stop exceeds the risk budget.")
    if initial_margin + opening_fee > available_balance:
        reasons.append("Initial margin plus opening fee exceeds available paper balance.")
    if equity <= 0 or (current_exposure + notional) / equity * 100 > max_exposure_pct:
        reasons.append("Position would exceed maximum portfolio notional exposure.")
    liq = None
    if side in {"long", "short"} and entry_price > 0 and quantity > 0 and initial_margin > 0:
        try:
            liq = estimate_isolated_liquidation_price(side, entry_price, quantity, initial_margin,
                                                       maintenance_margin_rate)
            if side == "long" and stop_loss <= liq:
                reasons.append("Stop loss is at or beyond estimated liquidation price.")
            if side == "short" and stop_loss >= liq:
                reasons.append("Stop loss is at or beyond estimated liquidation price.")
        except ValueError:
            reasons.append("Unable to calculate approximate liquidation price.")
    return FuturesRisk(not reasons, reasons, notional, initial_margin, opening_fee, liq, maintenance_margin_rate)


def unrealized_pnl(side: str, entry_price: float, mark_price: float, quantity: float) -> float:
    direction = 1 if side == "long" else -1
    return direction * (mark_price - entry_price) * quantity


def funding_payment(side: str, mark_price: float, quantity: float, funding_rate: float) -> float:
    """Positive return means a credit to the paper account; positive rate means longs pay."""
    notional = mark_price * quantity
    return -notional * funding_rate if side == "long" else notional * funding_rate


def liquidation_triggered(side: str, mark_price: float, liquidation_price: float) -> bool:
    return mark_price <= liquidation_price if side == "long" else mark_price >= liquidation_price


def utc_now():
    return datetime.now(timezone.utc)
