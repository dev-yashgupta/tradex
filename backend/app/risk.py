from app.config import settings
from app.schemas import TradeProposal, RiskDecision

def validate_proposal(p: TradeProposal, available_balance: float, open_positions: int,
                      current_daily_loss_pct: float = 0, current_exposure_pct: float = 0,
                      portfolio_equity: float | None = None) -> RiskDecision:
    reasons: list[str] = []
    if settings.trading_mode != "paper" or settings.live_trading_enabled:
        reasons.append("Only paper mode is supported in this build.")
    if p.market == "futures":
        reasons.append("Futures are research-only until a separately validated futures simulator is implemented.")
    if p.market == "spot" and p.side != "buy":
        reasons.append("Spot simulator accepts buy/long entries only; it does not simulate spot short selling.")
    if p.market == "spot" and p.leverage != 1:
        reasons.append("Spot paper positions must use 1x; leverage is only available in the isolated Futures simulator.")
    if p.confidence < settings.min_agent_confidence:
        reasons.append("Agent confidence is below the configured minimum.")
    if p.side == "buy" and p.stop_loss >= p.entry_price:
        reasons.append("For a buy/long proposal, stop loss must be below entry.")
    if p.side == "sell" and p.stop_loss <= p.entry_price:
        reasons.append("For a sell/short proposal, stop loss must be above entry.")
    if p.side == "buy" and p.take_profit <= p.entry_price:
        reasons.append("For a buy/long proposal, take profit must exceed entry.")
    if p.side == "sell" and p.take_profit >= p.entry_price:
        reasons.append("For a sell/short proposal, take profit must be below entry.")
    risk_per_unit = abs(p.entry_price - p.stop_loss)
    reward_per_unit = abs(p.take_profit - p.entry_price)
    if risk_per_unit <= 0 or reward_per_unit / risk_per_unit < settings.min_risk_reward:
        reasons.append("Risk/reward is below the configured minimum.")
    if available_balance <= 0:
        reasons.append("No available paper balance.")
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
    equity = portfolio_equity if portfolio_equity is not None else available_balance
    projected_exposure = current_exposure_pct + (p.quantity * p.entry_price / max(equity,1) * 100)
    if projected_exposure > settings.max_portfolio_exposure_pct:
        reasons.append("Proposal would exceed the total portfolio exposure limit.")
    return RiskDecision(approved=not reasons,reasons=reasons,max_notional=round(max_notional,8))
