# ORBIT Strategy Backtesting

## Goal and scope

The backtesting service compares simple deterministic scalping strategies on historical Binance public OHLCV data. It does not train a model, place orders, or guarantee that a strategy will perform similarly in the future.

## Data source and limits

- Spot klines: Binance public GET /api/v3/klines.
- USDⓈ-M Futures klines: Binance public GET /fapi/v1/klines.
- Futures funding: Binance public GET /fapi/v1/fundingRate; the historical funding record includes the mark price associated with a funding charge.
- No exchange account API key is required.
- Each run is capped at 20,000 closed candles. The endpoint validates the requested date range against the chosen interval.
- Futures historical funding history is capped at 2,000 records per run. The response warns when this cap is reached.
- The currently forming candle is discarded before backtesting.

Official references:
- Spot kline endpoint and timestamps: https://developers.binance.com/en/docs/catalog/core-trading-spot-trading/api/rest-api/market
- USDⓈ-M Futures kline and public market endpoints: https://developers.binance.com/en/docs/products/derivatives-trading-usds-futures/market-data/rest-api
- USDⓈ-M Futures funding history and the returned mark price: https://developers.binance.com/en/docs/catalog/core-trading-derivatives-trading-usd-s-m-futures/api/rest-api/market-data#get-funding-rate-history

## Current strategies

### 1. SMA crossover
- SMA 9 crossing above SMA 21: long.
- SMA 9 crossing below SMA 21: short on Futures only.
- Signals are evaluated on candles that have already closed.

### 2. VWAP + momentum
- Uses rolling 20-candle volume-weighted typical price.
- Requires SMA 9 / SMA 21 directional agreement, relative volume of at least 1.1x, and an RSI filter.
- Spot supports long entries; Futures supports long and short entries.

These are starter research strategies. They are not validated profitable strategies.

## Execution and accounting assumptions

- Signal calculation uses only data before the simulated entry candle.
- Entry occurs at the next candle open, with adverse fixed basis-point slippage.
- Stops and targets are checked against candle high/low.
- When a stop and target are both touched inside the same candle, the stop is assumed to execute first.
- A stop gap is filled at the candle open (then adverse slippage is applied).
- Entry and exit commission use one configurable constant fee rate. It is not a personalized Binance fee quote.
- Futures funding cashflows use the historical funding rate and historical funding mark price at the funding timestamp. Positive funding debits longs and credits shorts.
- Futures use a maximum 5x leverage and an exposure cap. Liquidation is not simulated in this OHLCV backtest; leveraged losses can be understated during large gaps.
- Order-book spread, depth, partial fills, queue priority, market impact and dynamic fee tiers are not modeled.
- Drawdown is measured on the closed-trade equity curve, not intratrade mark-to-market. It can therefore understate the true peak-to-trough drawdown.

## Train / test split

The default split is chronological 70% in-sample and 30% out-of-sample. The strategy is evaluated chronologically. Any position still open at the split is flattened at the first out-of-sample candle open (with adverse slippage) and counted as an in-sample trade. This prevents its later result from leaking into the test period. The out-of-sample return is chained from the in-sample ending balance so it reflects only additional test-period PnL rather than resetting to initial capital.

Do not repeatedly tune parameters against the same out-of-sample period. Reserve a later untouched period for final validation.

## Metrics

- Win rate: winning closed trades divided by all closed trades.
- Profit factor: gross winning net-PnL divided by absolute gross losing net-PnL.
- Net profit / return: after modeled fees, slippage and Futures funding.
- Expectancy: average net PnL per closed trade.
- Max drawdown: closed-trade equity peak-to-trough percentage.
- Average win / average loss.
- Separate in-sample and out-of-sample metrics.

A very high win rate alone is not evidence of an edge. Inspect trade count, profit factor, expectancy, drawdown, out-of-sample results and transaction-cost sensitivity together.

## API

### Run one strategy
POST /api/backtests/run

Example request:
{
  "symbol": "BTCUSDT",
  "market": "spot",
  "strategy": "sma_cross",
  "interval": "1m",
  "start_time_ms": 1763856000000,
  "end_time_ms": 1764460800000,
  "starting_balance": 10000,
  "slippage_bps": 5,
  "risk_per_trade_pct": 0.25,
  "max_exposure_pct": 20,
  "stop_pct": 0.004,
  "take_profit_rr": 1.8,
  "leverage": 1,
  "train_fraction": 0.7
}

### Compare both strategies
POST /api/backtests/compare

Use the same request fields and add strategies: ["sma_cross", "vwap_momentum"].

### Read saved reports
- GET /api/backtests/recent?limit=20
- GET /api/backtests/{backtest_id}

Reports are persisted to SQLite and recent summaries are also included in ORBIT agent research memory. Agents may critique historical performance; they do not automatically tune or switch strategy parameters.

## Next research work

1. Add a true event/tick replay mode for execution-sensitive scalping.
2. Add Binance symbol-specific tick size, step size and notional filters.
3. Add Futures maintenance bracket and liquidation modeling to a separate simulator.
4. Add walk-forward evaluation over multiple rolling windows.
5. Add bootstrap confidence intervals and sensitivity tests for fees/slippage.
6. Only then consider a controlled paper forward-test with frozen strategy settings.
