from app.config import settings
from app.schemas import TradeProposal, RiskDecision

def validate_proposal(p: TradeProposal, available_balance: float, open_positions: int,
                      current_daily_loss_pct: float = 0, current_exposure_pct: float = 0) -> RiskDecision:
    reasons: list[str] = []
    if settings.trading_mode != "paper":
        reasons.append("Only paper mode is supported in this build.")
    if settings.live_trading_enabled:
        reasons.append("Live trading is deliberately unsupported.")
    if p.market == "futures":
        reasons.append("Futures proposals are research-only until a separately validated simulator is implemented.")
    if p.side == "buy" and p.stop_loss >= p.entry_price:
        reasons.append("For a long/buy proposal, stop loss must be below entry.")
    if p.side == "sell" and p.stop_loss <= p.entry_price:
        reasons.append("For a short/sell proposal, stop loss must be above entry.")
    if p.side == "buy" and p.take_profit <= p.entry_price:
        reasons.append("For a long/buy proposal, take profit must exceed entry.")
    if p.side == "sell" and p.take_profit >= p.entry_price:
        reasons.append("For a short/sell proposal, take profit must be below entry.")
    risk_per_unit = abs(p.entry_price - p.stop_loss)
    reward_per_unit = abs(p.take_profit - p.entry_price)
    if risk_per_unit <= 0 or reward_per_unit / risk_per_unit < settings.min_risk_reward:
        reasons.append("Risk/reward is below the configured minimum.")
    if open_positions >= settings.max_open_positions:
        reasons.append("Maximum open paper positions reached.")
    if current_daily_loss_pct >= settings.max_daily_loss_pct:
        reasons.append("Daily loss circuit breaker active.")
    if current_exposure_pct >= settings.max_portfolio_exposure_pct:
        reasons.append("Portfolio exposure limit reached.")
    risk_budget = available_balance * settings.max_position_risk_pct / 100
    max_qty = risk_budget / risk_per_unit if risk_per_unit > 0 else 0
    max_notional = min(max_qty * p.entry_price, available_balance)
    if p.quantity * p.entry_price > max_notional:
        reasons.append("Requested quantity exceeds deterministic position-risk budget.")
    return RiskDecision(approved=not reasons, reasons=reasons, max_notional=round(max_notional, 8))
