import pytest

import app.walk_forward as walk_forward


def candles(count=300):
    return [
        {"open_time": i * 60_000, "close_time": i * 60_000 + 59_999,
         "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0, "volume": 1000.0}
        for i in range(count)
    ]


def test_expanding_folds_are_contiguous_and_training_precedes_test():
    folds = walk_forward.build_expanding_folds(300, folds=3, initial_train_fraction=0.5)
    assert len(folds) == 3
    assert folds[0]["train_end"] == folds[0]["test_start"]
    assert folds[0]["test_end"] == folds[1]["test_start"]
    assert folds[1]["test_end"] == folds[2]["test_start"]
    assert folds[-1]["test_end"] == 300
    assert folds[0]["train_end"] < folds[1]["train_end"] < folds[2]["train_end"]


@pytest.mark.parametrize("count,folds,fraction", [
    (50, 3, 0.5), (300, 1, 0.5), (300, 6, 0.5), (300, 3, 0.9),
])
def test_invalid_fold_configuration_is_rejected(count, folds, fraction):
    with pytest.raises(ValueError):
        walk_forward.build_expanding_folds(count, folds=folds, initial_train_fraction=fraction)


def test_walk_forward_uses_training_only_for_parameter_selection_and_unseen_test_windows(monkeypatch):
    rows = candles(300)
    calls = []

    def fake_backtest(history, **kwargs):
        calls.append({
            "last_close_time": int(history[-1]["close_time"]),
            "trade_start": kwargs.get("trade_start_timestamp_ms"),
            "strategy": kwargs["strategy"],
            "stop_pct": kwargs["stop_pct"],
            "take_profit_rr": kwargs["take_profit_rr"],
        })
        starting = float(kwargs["starting_balance"])
        trade_start = kwargs.get("trade_start_timestamp_ms")
        if trade_start is None:
            # Training-only fixture: this particular parameter set is the best scorer.
            if kwargs["strategy"] == "vwap_momentum" and kwargs["stop_pct"] == 0.003:
                metrics = {"total_trades": 8, "return_pct": 18.0, "max_drawdown_pct": 3.0,
                           "profit_factor": 2.0, "expectancy_per_trade": 20.0}
            else:
                metrics = {"total_trades": 8, "return_pct": 4.0, "max_drawdown_pct": 8.0,
                           "profit_factor": 1.1, "expectancy_per_trade": 2.0}
            return {"metrics": metrics, "ending_balance": starting + metrics["return_pct"],
                    "starting_balance": starting, "trades": []}

        # One deterministic OOS trade per fold; this report starts trading exactly
        # at the test boundary while its candle history includes prior warm-up data.
        trade = {"entry_time": int(trade_start), "exit_time": int(trade_start) + 60_000,
                 "net_pnl": 10.0}
        metrics = {"total_trades": 1, "net_profit": 10.0, "return_pct": 10.0 / starting * 100,
                   "max_drawdown_pct": 0.0, "win_rate_pct": 100.0, "profit_factor": "infinite",
                   "expectancy_per_trade": 10.0, "gross_profit": 10.0, "gross_loss": 0.0,
                   "winning_trades": 1, "losing_trades": 0, "average_win": 10.0, "average_loss": 0.0}
        return {"metrics": metrics, "ending_balance": starting + 10.0,
                "starting_balance": starting, "trades": [trade]}

    monkeypatch.setattr(walk_forward, "run_backtest", fake_backtest)
    report = walk_forward.run_walk_forward(
        rows, market="spot", symbol="BTCUSDT", interval="1m",
        strategies=["sma_cross", "vwap_momentum"], folds=3,
        initial_train_fraction=0.5, starting_balance=10_000,
        fee_rate=0.001, slippage_bps=5, leverage=1,
        stop_pct_grid=[0.002, 0.003], take_profit_rr_grid=[1.5, 2.0],
        minimum_training_trades=5,
    )

    tested = [fold for fold in report["folds"] if fold["status"] == "tested"]
    assert len(tested) == 3
    assert all(fold["selected_parameters"]["strategy"] == "vwap_momentum" for fold in tested)
    assert all(fold["selected_parameters"]["stop_pct"] == 0.003 for fold in tested)

    training_calls = [call for call in calls if call["trade_start"] is None]
    oos_calls = [call for call in calls if call["trade_start"] is not None]
    assert training_calls and oos_calls
    candidates_per_fold = 2 * 2 * 2
    for index, fold in enumerate(tested):
        test_start_time = rows[fold["test_start"]]["open_time"]
        # A test call may receive prior candles for warm-up, but the trade-start
        # timestamp is the first candle in that fold.
        assert any(call["trade_start"] == test_start_time for call in oos_calls)
        train_end_time = rows[fold["train_end"] - 1]["close_time"]
        fold_training_calls = training_calls[index*candidates_per_fold:(index+1)*candidates_per_fold]
        assert len(fold_training_calls) == candidates_per_fold
        assert all(call["last_close_time"] == train_end_time for call in fold_training_calls)

    assert report["aggregate_out_of_sample_metrics"]["total_trades"] == 3
    assert report["aggregate_out_of_sample_metrics"]["net_profit"] == pytest.approx(30.0)
    assert report["ending_balance"] == pytest.approx(10_030.0)
    assert report["promotion"] == "research_only_no_automatic_strategy_promotion"


def test_walk_forward_rejects_oversized_parameter_grid():
    with pytest.raises(ValueError, match="32 candidate combinations"):
        walk_forward.run_walk_forward(
            candles(), market="spot", symbol="BTCUSDT", interval="1m",
            strategies=["sma_cross", "vwap_momentum"],
            stop_pct_grid=[0.002, 0.003, 0.004, 0.005, 0.006, 0.007],
            take_profit_rr_grid=[1.5, 1.8, 2.0, 2.5, 3.0, 3.5],
        )
