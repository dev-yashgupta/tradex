# Futures paper model: assumptions and limitations

## Scope

This module simulates **isolated linear USDⓈ-M perpetual positions** for strategy research. It is not an exchange order client and cannot place live orders. Cross margin, hedge-mode multi-leg offsets, multi-assets collateral, exchange bracket tables, auto-deleveraging and insurance-fund behavior are not simulated.

## Inputs

A proposed paper position contains:
- Symbol and direction (long/short)
- Entry, stop and take-profit prices
- Base-asset quantity
- Integer leverage (configured maximum is 5x)
- Confidence and thesis

The tool obtains a fresh public mark price before the proposal is accepted. The deterministic risk layer then validates stop/target orientation, risk/reward, stop-loss risk budget, available paper balance, open-position count and portfolio notional exposure.

## Paper calculations

For a linear USDT contract:

- Notional = entry price × quantity
- Initial margin = notional ÷ leverage
- Unrealized P&L = direction × (mark price − entry price) × quantity
- Funding cashflow = −notional × funding rate for longs; +notional × funding rate for shorts
- Entry/exit fees and configurable adverse slippage are included.

A positive funding rate therefore debits long positions and credits short positions when a funding timestamp is crossed. The simulator applies a given observed funding timestamp at most once.

## Liquidation estimate: explicitly approximate

The implementation currently uses one configurable maintenance-margin rate (default 0.5%) and zero maintenance-amount deduction. It estimates an isolated liquidation threshold from position quantity, entry price and isolated initial margin.

This is intentionally **not Binance's exact liquidation formula**. Binance's published explanation uses the isolated wallet balance together with a maintenance-margin rate and a maintenance amount selected from notional-value tiers. The rate and maintenance amount change by symbol and position notional; fees and margin changes can also affect the result.

Official explanation: https://www.binance.com/en/support/faq/detail/b3c689c1f50a44cabb3a84e663b81d93

Binance also explains that Futures liquidation is driven by mark price and maintenance-margin requirements, not simply last traded price:
https://www.binance.com/en/support/faq/detail/360033525271

ORBIT labels every liquidation value as an **estimate**. Never use this simulator to select live leverage, calculate a real liquidation buffer or replace an exchange risk engine.

## Execution assumptions

- Entry and exit fills are simulated using a configurable adverse slippage in basis points.
- Entry/exit commissions are configurable and are not a live account fee quote.
- Stop and take-profit checks use the observed mark price in the paper monitor. Stop/target fill quality and gaps can differ from this approximation.
- If the estimate says liquidation is crossed, the position is closed at a simulated mark-derived price and the loss is capped at initial margin.
- Funding is only applied when the stream's reported next funding time has passed and the timestamp was not applied before.
- Stale/missing mark data means the monitor cannot update the position; it must be treated as a monitoring fault, not as proof the position is safe.

## Next accuracy improvements

Before comparing Futures strategies with Spot, improve the simulator with current exchange-provided maintenance brackets and maintenance-amount deductions per symbol, exact fee schedules, contract filters/quantity steps, mark-price gap handling, liquidation fee rules, and event-time funding settlement. All changes must be validated against Binance's documented examples and testnet observations.
