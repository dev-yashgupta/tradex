"""Expanding-window walk-forward parameter research.

For each fold, strategy parameters are selected only from candles that precede the
next validation window. The selected parameters are then frozen for the unseen
window. This module ranks robustness; it does not promote a strategy to trading.
"""
from __future__ import annotations

from typing import Any

from app.backtesting import ALLOWED_STRATEGIES, _metrics, run_backtest


def build_expanding_folds(
    candle_count: int, folds: int = 3, initial_train_fraction: float = 0.5,
) -> list[dict[str, int]]:
    if candle_count < 100:
        raise ValueError("At least 100 candles are required for walk-forward research.")
    if not 2 <= folds <= 5:
        raise ValueError("folds must be between 2 and 5.")
    if not 0.4 <= initial_train_fraction <= 0.8:
        raise ValueError("initial_train_fraction must be between 0.4 and 0.8.")
    first_test = int(candle_count * initial_train_fraction)
    remaining = candle_count - first_test
    if remaining < folds * 20:
        raise ValueError("Not enough candles remain for the requested number of validation folds.")
    base, extra = divmod(remaining, folds)
    result = []
    start = first_test
    for index in range(folds):
        size = base + (1 if index < extra else 0)
        end = start + size
        result.append({"fold": index + 1, "train_start": 0, "train_end": start,
                       "test_start": start, "test_end": end})
        start = end
    return result


def _selection_score(metrics: dict, minimum_trades: int) -> float | None:
    trades = int(metrics.get("total_trades", 0))
    if trades < minimum_trades:
        return None
    profit_factor = metrics.get("profit_factor")
    if profit_factor == "infinite":
        profit_factor_value = 3.0
    elif profit_factor is None:
        profit_factor_value = 0.0
    else:
        profit_factor_value = max(0.0, min(float(profit_factor), 3.0))
    expectancy = float(metrics.get("expectancy_per_trade", 0.0))
    # Penalize drawdown heavily; cap the contribution of profit factor so a small
    # handful of lucky trades cannot dominate the fold selection.
    return (
        float(metrics.get("return_pct", 0.0))
        - 1.5 * float(metrics.get("max_drawdown_pct", 0.0))
        + 0.35 * profit_factor_value
        + 0.10 * expectancy
    )


def run_walk_forward(
    candles: list[dict[str, Any]], *, market: str, symbol: str, interval: str,
    strategies: list[str], folds: int = 3, initial_train_fraction: float = 0.5,
    starting_balance: float = 10_000, fee_rate: float = 0.001,
    slippage_bps: float = 5, risk_per_trade_pct: float = 0.25,
    max_exposure_pct: float = 20, leverage: int = 1,
    stop_pct_grid: list[float] | None = None,
    take_profit_rr_grid: list[float] | None = None,
    funding_records: list[dict] | None = None, minimum_training_trades: int = 5,
) -> dict:
    if market not in {"spot", "futures"}:
        raise ValueError("market must be spot or futures")
    if market == "spot" and leverage != 1:
        raise ValueError("Spot walk-forward testing must use 1x leverage.")
    if market == "futures" and not 1 <= leverage <= 5:
        raise ValueError("Futures walk-forward leverage must be between 1x and 5x.")
    if not strategies or len(strategies) > 2 or any(x not in ALLOWED_STRATEGIES for x in strategies):
        raise ValueError("Choose one or two supported strategies.")
    if starting_balance <= 0 or fee_rate < 0 or slippage_bps < 0:
        raise ValueError("Invalid starting balance, fee or slippage.")
    if not 1 <= minimum_training_trades <= 100:
        raise ValueError("minimum_training_trades must be between 1 and 100.")

    stop_grid = stop_pct_grid or [0.002, 0.003, 0.004, 0.006]
    rr_grid = take_profit_rr_grid or [1.5, 1.8, 2.0, 2.5]
    if not 2 <= len(stop_grid) <= 6 or not 2 <= len(rr_grid) <= 6:
        raise ValueError("Each parameter grid must contain between 2 and 6 values.")
    if any(not 0.001 <= float(x) <= 0.05 for x in stop_grid):
        raise ValueError("Stop percentages must be between 0.1% and 5%.")
    if any(not 1.0 <= float(x) <= 5.0 for x in rr_grid):
        raise ValueError("Reward/risk targets must be between 1.0 and 5.0.")
    if len(set(stop_grid)) != len(stop_grid) or len(set(rr_grid)) != len(rr_grid):
        raise ValueError("Parameter grid values must be unique.")
    candidate_count = len(strategies) * len(stop_grid) * len(rr_grid)
    if candidate_count > 32:
        raise ValueError("Parameter search is capped at 32 candidate combinations.")

    fold_windows = build_expanding_folds(len(candles), folds, initial_train_fraction)
    current_equity = float(starting_balance)
    out_of_sample_trades: list[dict] = []
    fold_results: list[dict] = []
    skipped_folds = 0

    for window in fold_windows:
        train_end = window["train_end"]
        test_start = window["test_start"]
        test_end = window["test_end"]
        train_candles = candles[:train_end]
        test_candles = candles[:test_end]
        test_start_time = int(candles[test_start]["open_time"])
        candidates = []

        for strategy in strategies:
            for stop_pct in stop_grid:
                for target_rr in rr_grid:
                    train_report = run_backtest(
                        train_candles, market=market, strategy=strategy, symbol=symbol,
                        interval=interval, starting_balance=starting_balance,
                        fee_rate=fee_rate, slippage_bps=slippage_bps,
                        risk_per_trade_pct=risk_per_trade_pct,
                        max_exposure_pct=max_exposure_pct, stop_pct=float(stop_pct),
                        take_profit_rr=float(target_rr), leverage=leverage,
                        funding_records=funding_records,
                    )
                    metrics = train_report["metrics"]
                    score = _selection_score(metrics, minimum_training_trades)
                    candidates.append({
                        "strategy": strategy, "stop_pct": float(stop_pct),
                        "take_profit_rr": float(target_rr), "training_metrics": metrics,
                        "selection_score": score,
                    })

        eligible = [candidate for candidate in candidates if candidate["selection_score"] is not None]
        if not eligible:
            skipped_folds += 1
            fold_results.append({
                **window, "status": "insufficient_training_trades",
                "minimum_training_trades": minimum_training_trades,
                "candidate_count": candidate_count, "eligible_candidate_count": 0,
                "out_of_sample_metrics": None,
            })
            continue

        # Deterministic tie-break: higher score, then more training trades, then stable
        # lexical parameter ordering. No test-period values participate in selection.
        selected = max(eligible, key=lambda item: (
            item["selection_score"], item["training_metrics"]["total_trades"],
            item["strategy"], -item["stop_pct"], item["take_profit_rr"],
        ))

        test_report = run_backtest(
            test_candles, market=market, strategy=selected["strategy"], symbol=symbol,
            interval=interval, starting_balance=current_equity,
            fee_rate=fee_rate, slippage_bps=slippage_bps,
            risk_per_trade_pct=risk_per_trade_pct,
            max_exposure_pct=max_exposure_pct, stop_pct=selected["stop_pct"],
            take_profit_rr=selected["take_profit_rr"], leverage=leverage,
            funding_records=funding_records, split_timestamp_ms=test_start_time,
            trade_start_timestamp_ms=test_start_time,
        )
        test_trades = [
            trade for trade in test_report["trades"]
            if int(trade["entry_time"]) >= test_start_time
        ]
        current_equity = float(test_report["ending_balance"])
        out_of_sample_trades.extend(test_trades)
        fold_results.append({
            **window, "status": "tested", "candidate_count": candidate_count,
            "eligible_candidate_count": len(eligible),
            "selected_parameters": {
                "strategy": selected["strategy"], "stop_pct": selected["stop_pct"],
                "take_profit_rr": selected["take_profit_rr"],
            },
            "training_selection_score": round(float(selected["selection_score"]), 6),
            "training_metrics": selected["training_metrics"],
            "out_of_sample_metrics": test_report["metrics"],
            "out_of_sample_trade_count": len(test_trades),
            "out_of_sample_start_balance": round(test_report["starting_balance"], 8),
            "out_of_sample_end_balance": round(test_report["ending_balance"], 8),
            "out_of_sample_trades": test_trades,
        })

    equity = float(starting_balance)
    equity_curve = [equity]
    for trade in out_of_sample_trades:
        equity += float(trade["net_pnl"])
        equity_curve.append(equity)
    aggregate_metrics = _metrics(out_of_sample_trades, starting_balance, equity_curve)
    tested_folds = [f for f in fold_results if f["status"] == "tested"]
    positive_folds = sum(1 for f in tested_folds if f["out_of_sample_metrics"]["net_profit"] > 0)

    return {
        "symbol": symbol, "market": market, "interval": interval,
        "starting_balance": starting_balance, "ending_balance": round(current_equity, 8),
        "fold_count": len(fold_windows), "tested_fold_count": len(tested_folds),
        "skipped_fold_count": skipped_folds, "positive_out_of_sample_folds": positive_folds,
        "out_of_sample_positive_fold_ratio": round(positive_folds / len(tested_folds), 4) if tested_folds else 0,
        "aggregate_out_of_sample_metrics": aggregate_metrics,
        "folds": fold_results,
        "candidate_count_per_fold": candidate_count,
        "parameter_grid": {"stop_pct": [float(x) for x in stop_grid],
                           "take_profit_rr": [float(x) for x in rr_grid],
                           "strategies": strategies},
        "selection_method": "expanding-window training-only selection using net return, drawdown, profit factor and expectancy",
        "validation_method": "each fold tests the next unseen chronological window with earlier candles used only for indicator warm-up",
        "promotion": "research_only_no_automatic_strategy_promotion",
        "assumptions": {
            "fees": "constant configured fee rate",
            "slippage": "fixed adverse basis-point model",
            "funding": "historical Futures funding records and associated mark prices",
            "liquidation": "not modeled in OHLCV walk-forward simulation",
            "intrabar": "if stop and target hit within one candle, stop executes first",
            "drawdown": "closed-trade equity drawdown; intratrade drawdown is not captured",
        },
    }
