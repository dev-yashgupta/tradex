import pytest

import app.backtesting as backtesting


def candles(count=40):
    rows = []
    for i in range(count):
        rows.append({
            "open_time": i * 60_000, "close_time": i * 60_000 + 59_999,
            "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0, "volume": 1000.0,
        })
    return rows


def signal_once(monkeypatch, direction="long"):
    calls = {"count": 0}
    def fake_signal(history, strategy, market):
        calls["count"] += 1
        return direction if calls["count"] == 1 else None
    monkeypatch.setattr(backtesting, "strategy_signal", fake_signal)


def test_backtest_enters_on_next_candle_open_and_uses_conservative_same_bar_exit(monkeypatch):
    rows = candles()
    # The first signal is formed using candles 0..21; entry occurs at candle 22 open.
    rows[23]["high"] = 103.0
    rows[23]["low"] = 98.0  # Both target and stop are crossed; stop must win.
    signal_once(monkeypatch)
    report = backtesting.run_backtest(
        rows, market="spot", strategy="sma_cross", symbol="BTCUSDT", interval="1m",
        starting_balance=10_000, fee_rate=0, slippage_bps=0,
    )
    assert report["metrics"]["total_trades"] == 1
    trade = report["trades"][0]
    assert trade["entry_time"] == rows[22]["open_time"]
    assert trade["exit_reason"] == "stop_loss_same_bar_priority"
    assert trade["side"] == "long"


def test_backtest_net_profit_and_ending_balance_include_both_fees(monkeypatch):
    rows = candles()
    rows[23]["high"] = 103.0
    rows[23]["low"] = 100.0
    signal_once(monkeypatch)
    report = backtesting.run_backtest(
        rows, market="spot", strategy="sma_cross", symbol="BTCUSDT", interval="1m",
        starting_balance=10_000, fee_rate=0.001, slippage_bps=0,
    )
    trade = report["trades"][0]
    assert trade["exit_reason"] == "take_profit"
    assert trade["fees"] > 0
    assert report["ending_balance"] == pytest.approx(10_000 + report["metrics"]["net_profit"])
    assert trade["net_pnl"] < trade["gross_pnl"]


def test_futures_backtest_applies_funding_cashflow(monkeypatch):
    rows = candles()
    rows[23]["high"] = 103.0
    rows[23]["low"] = 100.0
    signal_once(monkeypatch)
    report = backtesting.run_backtest(
        rows, market="futures", strategy="sma_cross", symbol="BTCUSDT", interval="1m",
        starting_balance=10_000, fee_rate=0, slippage_bps=0, leverage=2,
        funding_records=[{"time": rows[23]["close_time"], "rate": 0.001, "mark_price": 101.0}],
    )
    trade = report["trades"][0]
    assert trade["funding_cashflow"] == pytest.approx(-2.02)  # Uses funding mark price, positive rate debits longs.


def test_spot_backtest_rejects_leverage():
    with pytest.raises(ValueError, match="Spot backtests must use 1x"):
        backtesting.run_backtest(
            candles(), market="spot", strategy="sma_cross", symbol="BTCUSDT",
            interval="1m", leverage=2,
        )


def test_unknown_strategy_is_rejected():
    with pytest.raises(ValueError, match="Unsupported strategy"):
        backtesting.strategy_signal(candles(30), "llm_magic", "spot")


def test_candle_parser_sorts_and_deduplicates_open_time():
    rows = [
        [60_000, "100", "102", "99", "101", "10", 119_999, "1000", 4, "5", "500", "0"],
        [0, "100", "101", "99", "100", "10", 59_999, "1000", 4, "5", "500", "0"],
        [60_000, "100", "103", "99", "102", "11", 119_999, "1100", 5, "6", "600", "0"],
    ]
    parsed = backtesting.parse_klines(rows)
    assert len(parsed) == 2
    assert parsed[0]["open_time"] == 0
    assert parsed[1]["close"] == 102


def test_in_sample_position_is_flattened_at_train_test_boundary(monkeypatch):
    rows = candles()
    # Avoid an ordinary stop/target exit before the split.
    rows[23]["high"] = 100.1
    rows[23]["low"] = 99.9
    rows[24]["open"] = 99.0
    signal_once(monkeypatch)
    split_time = rows[24]["open_time"]
    report = backtesting.run_backtest(
        rows, market="spot", strategy="sma_cross", symbol="BTCUSDT", interval="1m",
        starting_balance=10_000, fee_rate=0, slippage_bps=0,
        split_timestamp_ms=split_time,
    )
    assert report["trades"][0]["entry_time"] < split_time
    assert report["trades"][0]["exit_time"] == split_time
    assert report["trades"][0]["exit_reason"] == "train_test_boundary"
    assert report["out_of_sample_metrics"]["total_trades"] == 0


def test_futures_funding_is_applied_before_train_test_boundary_flatten(monkeypatch):
    rows = candles()
    rows[23]["high"] = 100.1
    rows[23]["low"] = 99.9
    signal_once(monkeypatch)
    split_time = rows[24]["open_time"]
    report = backtesting.run_backtest(
        rows, market="futures", strategy="sma_cross", symbol="BTCUSDT", interval="1m",
        starting_balance=10_000, fee_rate=0, slippage_bps=0, leverage=1,
        split_timestamp_ms=split_time,
        funding_records=[{"time": rows[23]["close_time"], "rate": 0.001, "mark_price": 101.0}],
    )
    trade = report["trades"][0]
    assert trade["exit_reason"] == "train_test_boundary"
    assert trade["exit_time"] == split_time
    assert trade["funding_cashflow"] < 0
    assert trade["net_pnl"] == pytest.approx(trade["funding_cashflow"])


def test_backtest_uses_bounded_indicator_lookback(monkeypatch):
    rows = candles(60)
    seen = []
    def fake_signal(history, strategy, market):
        seen.append(len(history))
        return None
    monkeypatch.setattr(backtesting, "strategy_signal", fake_signal)
    backtesting.run_backtest(rows, market="spot", strategy="sma_cross",
        symbol="BTCUSDT", interval="1m", fee_rate=0, slippage_bps=0)
    assert seen
    assert max(seen) == 22
