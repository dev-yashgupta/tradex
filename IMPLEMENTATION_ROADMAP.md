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
| 1 | Core hardening: configuration validation, provider health, feed freshness, position sizing, portfolio ledger and DB migrations | In progress; shared marked equity, stale-mark fail-closed checks and additive ledger migrations CI verified |
| 2 | Binance market data: REST, routed WebSockets, candle warm-up, normalized market events | Implemented; live integration still needs local verification |
| 3 | Agent runtime: specialist roles, tool allow-list, task/event trace, memory, budgets and failure handling | Implemented baseline; provider timeouts, call/token budgets and persisted traces CI verified; richer task state machine pending |
| 4 | Strategy research: indicator signals, paper execution, historical backtests and report persistence | Partial; execution assumptions need stronger validation |
| 5 | Walk-forward validation and bounded parameter research with untouched test windows | Implemented; CI verified; historical run validation pending |
| 6 | Execution simulation: symbol filters, bid/ask/depth, latency, gaps, fees and realistic paper fills | In progress; depth-walk full-fill simulation, weighted average price, impact cap, stale-book/latency gate and BBO consistency checks implemented; durable partial fills and calibrated latency replay pending |
| 7 | Autonomous paper forward-test, pause controls, kill switches, reconciliation and operational dashboard | In progress; persistent equity snapshots, drawdown history, race-safe permits, restart recovery and worker health observability implemented; actual forward-test evidence pending |
| 8 | Integration/end-to-end tests, security review, local packaging and operator guide | In progress; Windows setup script, backend tests, frontend build and FastAPI startup smoke test now run in Windows CI; local workstation smoke test and security review pending |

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
- Shared portfolio tests cover marked Spot and Futures unrealized P&L and fail-closed missing marks. AI usage reporting distinguishes complete cost totals from partial subtotals; duplicate trace/usage routes are regression-tested.
- CI run `46407935994` passed backend tests and frontend production build for the shared portfolio valuation, partial-cost accounting, unique route registration, and dashboard mark-pending warning.
- Background-worker health now distinguishes a running worker from one repeatedly failing. Health exposes last success age, last error type and consecutive failures for autonomous cycles, position monitoring, and open-position watchlist recovery; the dashboard displays those states.
- The position monitor persists paper equity snapshots at a configurable, database-throttled interval (default 60 seconds). The history API returns chronological points, marking completeness, and max drawdown from fully marked samples; the dashboard plots the complete equity curve.
- CI run `46408903223` passed backend tests and frontend production build for snapshot persistence/throttling, history order/drawdown, and the forward-test dashboard.
- Windows 11 scripts `scripts/setup_windows.bat` and `scripts/start_windows.bat` now install dependencies, preserve an existing backend `.env`, and launch FastAPI/Vite on loopback. Their repository state passed CI run `46409190906`; an actual Windows workstation launch is not yet verified.
- Latest CI run `46390270328` passed backend tests and frontend production build, including control-state transitions, pause/kill short-circuit behavior and registered API route tests.

## Current implementation notes

- The shared portfolio valuation now marks Spot at a fresh best bid (REST BBO fallback, then explicitly labelled last-price proxy) and Futures at fresh mark price. It includes unrealized P&L, open fees, funding and margin. If any open position cannot be marked, available balance is zero and new entries are blocked.
- The Spot/Futures executors independently acquire a conditional database entry permit. A kill switch activated during model review is tested to block the in-flight proposal before a paper row is created. Market monitoring remains active while paused.
- Open position symbols are pinned onto the streaming watchlist after restart, even outside the top-volume scan. Futures positions recover missing WebSocket marks/books over public REST, and due funding history must reconcile before an exit is committed.
- SQLite startup migrations are covered for legacy Spot and Futures ledgers, including missing Futures funding and exit columns.
- AI usage cost totals are now shown only when both provider input/output rates and token usage are known for every call; otherwise only a labelled partial subtotal is exposed. AI routes are registered once.
- CI run `46407768501` passed backend tests and frontend production build after the shared portfolio, AI cost accounting, and route clean-up changes.

- Top-20 partial depth snapshots are ingested for Spot and USD-M Futures public feeds. Autonomous entries now walk the correct book side, calculate weighted-average price and impact, apply configured adverse slippage, add a latency age budget, validate both sides against live BBO, and reject stale, over-impact or partial-liquidity fills. The autonomous worker only triggers AI research when both depth sides are present and fresh enough for the configured latency budget. Partial fills are not persisted as open positions yet; durable partial-fill accounting and calibrated latency replay remain pending.
- The current Futures liquidation estimate is a constant-maintenance-rate approximation, not Binance's tiered liquidation engine.
- The current OHLCV backtester cannot reconstruct intrabar tick order, order-book queue priority, market impact, partial fills, or full liquidation behavior.
- The existing agent trace and paper ledger are not yet a production-grade event-sourced execution ledger.
