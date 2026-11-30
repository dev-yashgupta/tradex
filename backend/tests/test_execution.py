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
