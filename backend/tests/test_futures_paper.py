from app.futures_paper import (
    estimate_isolated_liquidation_price, funding_payment, unrealized_pnl,
    liquidation_triggered, validate_futures_paper_proposal,
)
from app.config import settings


def validate(**overrides):
    data = dict(side="long", entry_price=100, stop_loss=98, take_profit=105,
        quantity=1, leverage=3, available_balance=10_000, open_positions=0,
        current_exposure=0, equity=10_000, confidence=0.9, fee_rate=0.0005,
        max_risk_pct=0.25, max_exposure_pct=20, max_positions=3,
        min_rr=1.5, min_confidence=0.65, maintenance_margin_rate=0.005, max_leverage=5)
    data.update(overrides)
    return validate_futures_paper_proposal(**data)


def test_isolated_liquidation_estimate_is_below_long_entry():
    margin = 100 / 5
    price = estimate_isolated_liquidation_price("long", 100, 1, margin, 0.005)
    assert 79 < price < 81


def test_isolated_liquidation_estimate_is_above_short_entry():
    margin = 100 / 5
    price = estimate_isolated_liquidation_price("short", 100, 1, margin, 0.005)
    assert 119 < price < 121


def test_long_futures_paper_proposal_passes_risk():
    result = validate()
    assert result.approved
    assert result.initial_margin > 0
    assert result.estimated_liquidation_price < 98


def test_short_futures_paper_proposal_passes_risk():
    result = validate(side="short", stop_loss=102, take_profit=95)
    assert result.approved
    assert result.estimated_liquidation_price > 102


def test_excessive_leverage_is_rejected():
    result = validate(leverage=10)
    assert not result.approved
    assert any("Leverage" in reason for reason in result.reasons)


def test_position_over_risk_budget_is_rejected():
    result = validate(quantity=100)
    assert not result.approved


def test_positive_funding_rate_is_paid_by_long_and_credited_to_short():
    long_cashflow = funding_payment("long", 100, 2, 0.001)
    short_cashflow = funding_payment("short", 100, 2, 0.001)
    assert long_cashflow == -0.2
    assert short_cashflow == 0.2


def test_unrealized_pnl_and_liquidation_direction():
    assert unrealized_pnl("long", 100, 101, 2) == 2
    assert unrealized_pnl("short", 100, 99, 2) == 2
    assert liquidation_triggered("long", 79, 80)
    assert liquidation_triggered("short", 121, 120)

def test_daily_loss_limit_blocks_futures_even_when_margin_is_available():
    result = validate(current_daily_loss_pct=2.0, max_daily_loss_pct=2.0)
    assert not result.approved
    assert any("Daily loss circuit breaker" in reason for reason in result.reasons)
