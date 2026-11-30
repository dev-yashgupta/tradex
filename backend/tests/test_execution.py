import pytest

from app.execution import adverse_fill_price


def test_buy_fill_applies_adverse_positive_slippage():
    assert adverse_fill_price(100.0, "buy", 5) == pytest.approx(100.05)


def test_long_fill_applies_adverse_positive_slippage():
    assert adverse_fill_price(100.0, "long", 5) == pytest.approx(100.05)


def test_sell_fill_applies_adverse_negative_slippage():
    assert adverse_fill_price(100.0, "sell", 5) == pytest.approx(99.95)


def test_short_fill_applies_adverse_negative_slippage():
    assert adverse_fill_price(100.0, "short", 5) == pytest.approx(99.95)


@pytest.mark.parametrize("price,side,bps", [
    (0, "buy", 5), (-1, "buy", 5), (100, "hold", 5),
    (100, "buy", -1), (100, "buy", 10001),
])
def test_invalid_fill_inputs_are_rejected(price, side, bps):
    with pytest.raises(ValueError):
        adverse_fill_price(price, side, bps)



def test_depth_fill_walks_asks_and_prices_buy_with_weighted_average():
    from app.execution import simulate_depth_fill
    result = simulate_depth_fill([[100, 1], [101, 2]], 2, "buy",
        max_impact_bps=150, extra_slippage_bps=0)
    assert result["status"] == "filled"
    assert result["filled_quantity"] == pytest.approx(2)
    assert result["average_book_price"] == pytest.approx(100.5)
    assert result["impact_bps"] == pytest.approx(50)
    assert result["fill_price"] == pytest.approx(100.5)


def test_depth_fill_walks_bids_for_sell_and_reports_partial_liquidity():
    from app.execution import simulate_depth_fill
    result = simulate_depth_fill([[100, 1], [99, 1]], 3, "sell",
        max_impact_bps=200, extra_slippage_bps=0)
    assert result["status"] == "partial"
    assert result["filled_quantity"] == pytest.approx(2)
    assert result["unfilled_quantity"] == pytest.approx(1)
    assert result["average_book_price"] == pytest.approx(99.5)


def test_depth_fill_rejects_stale_book_after_latency_and_impact_cap():
    from app.execution import simulate_depth_fill
    stale = simulate_depth_fill([[100, 10]], 1, "buy", depth_age_seconds=1.95,
        latency_ms=100, max_depth_age_seconds=2)
    assert stale["status"] == "rejected"
    assert stale["reason"] == "order_book_too_old_after_latency"
    impact = simulate_depth_fill([[100, 1], [101, 5]], 2, "buy",
        max_impact_bps=50, extra_slippage_bps=0)
    assert impact["status"] == "partial"
    assert impact["filled_quantity"] == pytest.approx(1)



@pytest.mark.parametrize("kwargs", [
    {"paper_execution_latency_ms": -1},
    {"paper_execution_latency_ms": 5001},
    {"paper_max_depth_age_seconds": 0},
    {"paper_max_depth_age_seconds": 11},
    {"paper_max_depth_impact_bps": -1},
    {"paper_max_depth_impact_bps": 101},
])
def test_depth_execution_assumptions_are_bounded(kwargs):
    from pydantic import ValidationError
    from app.config import Settings
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **kwargs)
