# TradeX / ORBIT implementation roadmap

This roadmap is the source of truth for the step-by-step build. Each stage is committed to `main`, tested, and then marked complete only when its code and verification exist.

## Product boundary

- Goal: autonomous multi-agent crypto research and paper trading with a live dashboard.
- Runtime: local development on Windows 11; 8 GB RAM / i5 or Ryzen 5 class machine.
- Exchange data: Binance public Spot and USDⓈ-M Futures APIs.
- AI: provider APIs; no locally trained or hosted model.
- Trading: fully autonomous paper trading only during development. Live order execution remains out of scope until a separate safety, testnet, account-eligibility, and security review.

## Build stages

| Stage | Scope | Status |
|---|---|---|
| 0 | Repository audit, architecture, safety boundaries and reproducible CI | Complete; ongoing maintenance |
| 1 | Core hardening: configuration validation, provider health, feed freshness, position sizing, portfolio ledger and DB migrations | In progress; several risk/accounting controls implemented |
| 2 | Binance market data: REST, routed WebSockets, candle warm-up, normalized market events | Implemented; live integration still needs local verification |
| 3 | Agent runtime: specialist roles, tool allow-list, task/event trace, memory, budgets and failure handling | Implemented baseline; provider timeouts, call/token budgets and persisted traces CI verified; richer task state machine pending |
| 4 | Strategy research: indicator signals, paper execution, historical backtests and report persistence | Partial; execution assumptions need stronger validation |
| 5 | Walk-forward validation and bounded parameter research with untouched test windows | Implemented; CI verified; historical run validation pending |
| 6 | Execution simulation: symbol filters, bid/ask/depth, latency, gaps, fees and realistic paper fills | In progress; filters and BBO fills implemented, depth/latency pending |
| 7 | Autonomous paper forward-test, pause controls, kill switches, reconciliation and operational dashboard | In progress; persistent pause/kill controls implemented, forward-test/reconciliation pending |
| 8 | Integration/end-to-end tests, security review, local packaging and operator guide | Pending |

## Completion rules

1. No stage is complete just because files were committed. It needs tests and a passing CI run.
2. A model can research and propose; deterministic code alone validates and records simulated positions.
3. A missing provider, stale feed, invalid schema, risk failure or database failure must not open a position.
4. No strategy is promoted based only on in-sample metrics. Walk-forward and unseen forward-test evidence are required.
5. Historical simulations must disclose their assumptions and known omissions.
6. No claim of maximum profit or guaranteed returns is made. Optimization is for measured, risk-adjusted robustness—not for maximizing a backtest headline.

## Latest verified work

- Walk-forward expanding-window research API, parameter-grid cap, SQLite report persistence, agent-memory summaries and dashboard controls are implemented.
- Regression tests cover training-only parameter selection, unseen-window trade-start gating, fold continuity and API route ordering.
- CI run `46388216273` passed both backend tests and frontend production build for the walk-forward/dashboard/route-order implementation.
- Risk hardening requires independently fresh book and closed-candle data; Futures signals also require a fresh mark. Entries use live best ask/bid, re-fetch prices before paper execution, apply adverse slippage once before risk sizing, normalize to Binance symbol filters, and block manual proposal bypass. Spot/Futures paper exits prefer executable BBO while mark/last price triggers exits.
- SQLite-persisted operator pause/resume and a latched kill switch block new autonomous entries while leaving market data and open-position monitors running. Reset is explicit and does not auto-resume.
- AI runtime caps provider calls per cycle, provider/cycle wall-clock time, concurrent requests, prompt characters, output tokens and Gemini tool calls. Provider/task traces persist token usage, latency, status, and request ID without saving prompts or secrets. Dollar-cost estimate remains null until current per-account rates are configured.
- CI run `46391658265` passed backend tests and frontend production build for AI provider budgets, traces, usage APIs, and dashboard.
- Latest CI run `46390270328` passed backend tests and frontend production build, including control-state transitions, pause/kill short-circuit behavior and registered API route tests.

## Current implementation notes

- The current Futures liquidation estimate is a constant-maintenance-rate approximation, not Binance's tiered liquidation engine.
- The current OHLCV backtester cannot reconstruct intrabar tick order, order-book queue priority, market impact, partial fills, or full liquidation behavior.
- The existing agent trace and paper ledger are not yet a production-grade event-sourced execution ledger.
