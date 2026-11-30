# ORBIT Walk-Forward Strategy Research

## What it does

Walk-forward validation repeatedly selects a strategy/parameter combination using only an earlier training window, freezes those parameters, and measures them on the next unseen chronological window. The training window expands after each fold.

This is a research evaluation, not an automated strategy promoter. No selected parameter is written into the live paper-trading configuration.

## API

### Run a walk-forward study
POST /api/backtests/walk-forward

Example request:
```json
{
  "symbol": "BTCUSDT",
  "market": "spot",
  "strategies": ["sma_cross", "vwap_momentum"],
  "interval": "1m",
  "start_time_ms": 1763856000000,
  "end_time_ms": 1764460800000,
  "starting_balance": 10000,
  "slippage_bps": 5,
  "risk_per_trade_pct": 0.25,
  "max_exposure_pct": 20,
  "leverage": 1,
  "folds": 3,
  "initial_train_fraction": 0.5,
  "minimum_training_trades": 5,
  "stop_pct_grid": [0.002, 0.003, 0.004, 0.006],
  "take_profit_rr_grid": [1.5, 1.8, 2.0, 2.5]
}
```

### Reports
- GET /api/backtests/walk-forward/recent?limit=20
- GET /api/backtests/walk-forward/{walk_forward_id}

Reports are persisted in the local SQLite database and a compact summary is added to ORBIT's research memory for later AI critique.

## Fold methodology

- Expanding window: each training window contains all available candles before that fold's test start.
- The engine selects parameters on training-only data using a bounded score that includes net return, maximum closed-trade drawdown, profit factor and expectancy.
- Candidates must satisfy a minimum training trade count. If none qualify, that fold is marked `insufficient_training_trades` and no test result is claimed.
- The chosen strategy and parameters are frozen for the next unseen test window.
- Earlier candles are passed to the test run only to warm up indicator lookbacks; the `trade_start_timestamp_ms` gate prevents entries before the test boundary.
- Out-of-sample equity is chained sequentially across tested folds.
- The grid is capped at 32 candidate combinations per fold. Defaults are two strategies × four stop sizes × four reward/risk targets.
- The run is capped at 20,000 closed candles and uses public Binance historical data.

## Selection score

The training selection score is:

`return_pct - 1.5 × max_drawdown_pct + 0.35 × capped_profit_factor + 0.10 × expectancy_per_trade`

Profit factor is capped at 3 for scoring so a small sample with one outsized winner cannot dominate solely through an infinite/undefined profit-factor value. The minimum trade count is a separate eligibility rule.

## Important limitations

- OHLCV backtests cannot reconstruct the exact intrabar trade path, bid/ask queue, market impact, partial fills or latency.
- Futures funding history is used, but liquidation is not simulated in this OHLCV research engine.
- Drawdown is based on closed trades and may understate intratrade drawdown.
- Parameter grids are deliberately small. A good walk-forward result is not evidence of a guaranteed edge or future profitability.
- Do not repeatedly refine parameters against the same validation windows. Keep a later untouched period for final assessment.
- ORBIT records results for AI critique only. There is no automatic strategy promotion or live execution.
