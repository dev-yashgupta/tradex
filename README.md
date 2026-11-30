# TradeX / ORBIT — Multi-Agent Crypto Trading Research

ORBIT is an agentic crypto-market research and **autonomous paper-trading** platform. Specialist model providers review market evidence, a Gemini chief agent can call allow-listed market tools, and a deterministic risk guardian validates every proposal before a simulator records a paper position.

> **Safety boundary:** paper mode only. There is no authenticated exchange order client or live order-placement endpoint in this build. Spot paper trading and an approximate isolated USDⓈ-M Futures paper simulator are enabled; Futures liquidation is an estimate, not an exchange calculation. Never expose provider or exchange secrets to agents or the frontend.

## Agent team

- Chief orchestrator — Gemini: plans investigations, chooses allow-listed tools, examines evidence and may submit one paper proposal per cycle.
- Market context analyst — DeepSeek: independently reviews Spot/Futures liquidity, volume, volatility and funding evidence.
- Independent reviewer — Claude: challenges the trade thesis and identifies missing evidence and risks.
- Technical analysis — Python: computes deterministic candle/volume features; no model training.
- Risk guardian — Python: applies hard position-size, risk/reward, exposure, daily-loss and confidence gates.
- Paper executors — Python: simulates Spot buy entries and isolated Futures long/short positions with fees, slippage, funding cashflows, mark-price exits and an approximate liquidation threshold.
- Persistent memory — SQLite: stores agent activity, paper trades and outcomes.

Model identifiers are configurable in `backend/.env`. Verify model access and IDs in each provider console before use.

## Real-time market data milestone

The backend has a public-only Binance WebSocket market-data supervisor:

- Spot combined streams for `bookTicker`, top-20 partial depth snapshots (`depth20@100ms`), `aggTrade` and 1-minute klines.
- USDⓈ-M Futures routed streams: `/public` for `bookTicker` and top-20 partial depth snapshots (`depth20@100ms`); `/market` for `aggTrade`, `markPrice` and 1-minute klines.
- Watchlists are refreshed every five minutes from the existing liquid-market scanner.
- Reconnect with exponential backoff, planned 23-hour connection rotation, feed health/staleness state and bounded subscriber queues.
- A local FastAPI WebSocket at `/ws/market` broadcasts normalized events to the dashboard.
- REST remains available for full market snapshots; WebSockets are for incremental updates.
- A bounded market analytics service merges the split Futures `/public` book-ticker feed with `/market` trades/mark-price/klines by symbol.
- Deterministic 1m scalping features include SMA trend, momentum, RSI, ATR, rolling VWAP, relative volume, spread, order-book imbalance and recent buy/sell flow.
- Only fresh watch signals meeting configured thresholds are exposed to the agent tools; signals are research cues, not predictive guarantees.
- A bounded latest-event cache and short rolling trade-flow window are kept in memory. Top-20 depth snapshots are normalized with quote-depth totals and levels for depth-walk paper execution. High-frequency raw ticks are not written to SQLite.

Official Binance references:
- Spot stream format, combined streams, ping frames and 24h connection duration: https://github.com/binance/binance-spot-api-docs/blob/master/web-socket-streams.md
- USD-M routed WebSocket upgrade notice: https://www.binance.com/en-IN/support/announcement/detail/ebf9b0aa9eca4ff3804eef6fb09ba32a
- USD-M routed public/market stream paths: https://developers.binance.me/en/docs/products/derivatives-trading-usds-futures/websocket-market-streams/Connect

## Autonomous testing mode

- `TRADING_MODE=paper` and `LIVE_TRADING_ENABLED=false` are enforced.
- `AUTONOMOUS_PAPER_ENABLED=true` starts the autonomous research loop when the backend launches. The worker triggers a new AI cycle only for a new signal with both sides of a fresh depth snapshot inside the configured latency-age budget.
- Spot paper proposals are gated by deterministic risk checks.
- Futures paper positions support isolated long/short simulation up to configurable 5x leverage, with margin reservation, funding cashflows, fees, slippage, mark-price stops/targets and estimated liquidation handling.
- The liquidation estimate uses a fixed maintenance-margin rate and omits exchange notional tiers/maintenance amounts; it is not Binance-exact. Read `backend/docs/FUTURES_PAPER_MODEL.md` before interpreting simulator results.
- Autonomous entries walk the captured ask/bid levels, calculate weighted-average fill price and book impact, add configured adverse slippage and a latency freshness budget, and reject stale, over-impact or partial-liquidity entries. Partial fills are reported by the fill engine but are not persisted as positions until durable partial-fill accounting is implemented.
- Defaults: `PAPER_EXECUTION_LATENCY_MS=100`, `PAPER_MAX_DEPTH_AGE_SECONDS=2`, `PAPER_MAX_DEPTH_IMPACT_BPS=8`. These are conservative simulation assumptions, not measured exchange latency or calibrated market impact.
- Simulated fills are estimates, not guaranteed exchange fills. Fee and slippage assumptions are configurable.

## Historical strategy backtesting

The backtesting lab uses Binance public Spot and USDⓈ-M Futures OHLCV klines, plus historical Futures funding rates. No exchange account/API key is required.

- Strategies: SMA 9/21 crossover and VWAP + momentum.
- Markets: Spot long-only and Futures long/short, up to 5x simulated leverage.
- Costs: configurable constant commission and adverse slippage; historical Futures funding uses the mark price returned with the funding record.
- Entry: next candle open after the closed-candle signal. If stop and target are both hit within a candle, the stop is assumed first.
- Validation: chronological 70/30 in-sample/out-of-sample split, win rate, profit factor, net profit, expectancy and drawdown.
- Limits: 20,000 closed candles and 2,000 funding records per run.
- Saved reports: SQLite; prior backtest summaries are included in agent research memory.

OHLCV cannot reveal the true path inside a candle. Market impact, order-book execution, partial fills and dynamic account fee tiers are not modeled. The Futures OHLCV backtest does not simulate liquidation. Drawdown uses the closed-trade equity curve and can understate intratrade drawdown. See backend/docs/STRATEGY_BACKTESTING.md for the full method and assumptions.

API:
- POST /api/backtests/run
- POST /api/backtests/compare
- GET /api/backtests/recent?limit=20
- GET /api/backtests/{backtest_id}

Backtests are research only. No report enables live execution or automatically promotes a strategy.


## Walk-forward strategy validation

The expanding-window walk-forward engine selects bounded strategy parameters using only earlier training candles, then freezes the selection and evaluates it on the next unseen chronological window. It supports the initial SMA crossover and VWAP + momentum strategies for Spot and Futures, with historical funding records for Futures.

- POST `/api/backtests/walk-forward`
- GET `/api/backtests/walk-forward/recent?limit=20`
- GET `/api/backtests/walk-forward/{walk_forward_id}`

Each report records fold-specific training selections, out-of-sample trades and aggregate results. Candidate search is capped at 32 combinations per fold. Folds with too few training trades are skipped rather than claiming a result. Prior walk-forward summaries are supplied to the AI research team as evidence for critique; results are not automatically promoted to paper execution. See `backend/docs/WALK_FORWARD_RESEARCH.md`.


## Operator controls and emergency pause

The dashboard exposes a SQLite-persisted autonomous control state:

- `GET /api/system/control` — current pause/kill state.
- `POST /api/system/pause` — stop new autonomous research/proposals.
- `POST /api/system/resume` — resume only when the kill switch is not latched.
- `POST /api/system/kill-switch` — latch the kill switch and block new proposals.
- `POST /api/system/reset-kill-switch` — requires the exact JSON confirmation `{"confirmation":"RESET ORBIT"}`; reset leaves the application paused until a separate Resume action.

Pausing or activating the kill switch does **not** stop public market feeds or open-position monitors. Existing paper positions continue to be evaluated for stop/target/funding events. This is a local paper-trading safety control, not a substitute for an exchange-side emergency control. The API is intended to be bound to loopback for local development.



## Portfolio valuation and position recovery

The dashboard and autonomous risk checks use the same shared Spot/Futures portfolio valuation:

- Open Spot positions are marked using a fresh WebSocket best bid, then public REST best bid; a REST last-price proxy is clearly labelled when the book is unavailable.
- Open Futures positions are marked using a fresh mark-price event or public REST mark-price fallback. Mark price remains separate from executable bid/ask exit fills.
- Equity includes Spot and Futures unrealized P&L, open entry fees, Futures funding, and isolated margin.
- If any open position cannot be marked, available balance is set to zero and the daily-loss guard blocks new entries. The dashboard shows **Mark pending** rather than presenting the partial equity as reliable.
- Open position symbols are pinned to WebSocket subscriptions after restart, even if they are no longer among the top-volume symbols.
- Futures positions continue to be monitored while autonomous research is paused or disabled. Public REST mark/book fallbacks support recovery after a WebSocket restart.
- SQLite startup migrations add missing legacy Spot/Futures ledger fields, including Futures funding and exit metadata.

The conditional database entry permit is enforced inside both Spot and Futures paper executors. It re-checks persisted Pause/Kill state immediately before an entry write, so a proposal generated while the model is reasoning is rejected when the operator activates a stop.

Paper forward-test history:
- `GET /api/paper/portfolio/history?limit=1440` returns chronological, persisted equity snapshots and marking completeness.
- The position monitor records snapshots at the configured `PORTFOLIO_SNAPSHOT_INTERVAL_SECONDS` (default 60 seconds), with a database-backed throttle that survives restarts.
- The API calculates max drawdown using fully marked samples only; incomplete samples remain visible and are never silently treated as valid equity points.

## AI provider budgets, traces and usage

ORBIT applies bounded external-provider calls:

- Maximum provider calls per cycle: `AI_MAX_AGENT_CALLS_PER_CYCLE` (Gemini is reserved first; configured specialist calls use the remaining budget).
- Provider timeout: `AI_PROVIDER_TIMEOUT_SECONDS`.
- Whole autonomous AI cycle timeout: `AI_CYCLE_TIMEOUT_SECONDS`.
- Concurrent provider requests: `AI_MAX_CONCURRENT_CALLS`.
- Prompt length and output tokens are capped by `AI_MAX_PROMPT_CHARS`, `AI_SPECIALIST_MAX_OUTPUT_TOKENS` and `AI_ORCHESTRATOR_MAX_OUTPUT_TOKENS`.
- Gemini function calls are capped by `AI_MAX_TOOL_CALLS_PER_CYCLE`.

Each completed, failed or timed-out model task records provider/model, latency, token counts and request ID (when supplied). Raw prompts and API credentials are not saved.

API:
- `GET /api/ai/traces?limit=50`
- `GET /api/ai/traces?cycle_id=<cycle-id>`
- `GET /api/ai/usage?limit=100`

Token usage is available when returned by the provider. Dollar cost remains unknown until you configure current per-million-token rates matching your actual provider account, billing tier and model in `backend/.env`. Do not treat unconfigured cost as zero.


### Background worker health

`GET /api/health` includes a `worker_status` object for the autonomous cycle worker, paper-position monitor, and open-position watchlist recovery worker. Each entry exposes state, last successful timestamp/age, consecutive failures, and last exception type. Overall health changes to `degraded` while a worker has unresolved consecutive failures; the dashboard shows the same worker-level status.

## One-command Windows 11 setup

Requirements: Python 3.11 or newer, Node.js 20 or newer, and npm. The setup script uses `python.exe` from your Windows PATH; the separate `py` launcher is not required. Python 3.15 is included in backend CI testing.

From the repository root, run:

```bat
scripts\setup_windows.bat
```

Review `backend\.env` and add your Gemini API key (DeepSeek/Anthropic are optional). The setup script preserves an existing `.env` file and installs dependencies without exposing or printing credentials.

Then run:

```bat
scripts\start_windows.bat
```

The launcher starts FastAPI and Vite in separate terminal windows, bound to loopback only:
- Dashboard: http://127.0.0.1:5173
- API docs: http://127.0.0.1:8000/docs

Close both ORBIT terminal windows to stop the local processes. Live exchange orders remain disabled.

## Quick start — Windows 11

### Backend

```powershell
cd backend
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
# Add your GEMINI_API_KEY. DeepSeek/Anthropic keys are optional.
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

### Frontend

In a second terminal:

```powershell
cd frontend
npm install
npm run dev
```

Dashboard: http://localhost:5173  
Backend API docs: http://127.0.0.1:8000/docs  
Market WebSocket: ws://127.0.0.1:8000/ws/market  
Feed status: http://127.0.0.1:8000/api/market/stream/status  
Scalping signals: http://127.0.0.1:8000/api/market/signals  
Futures paper positions: http://127.0.0.1:8000/api/paper/futures/positions  
Futures paper portfolio: http://127.0.0.1:8000/api/paper/futures/portfolio

## Run tests

```powershell
cd backend
pytest
```

## Development roadmap

1. Validate local install, provider keys, market WebSockets and dashboard stream.
2. Build a dedicated Futures paper simulator including leverage, margin, funding, liquidation and mark-price handling.
3. Add 1m/5m scalping strategies and realistic backtesting with commissions, spread and slippage.
4. Add news/on-chain connectors and source-grounded research memory.
5. Add model usage/cost reporting and agent trace inspection.
6. Consider live exchange connectivity only after eligibility, testnet, security and legal checks and explicit separate authorization.

## Security

Never commit `.env`, API keys, exchange secrets, account identifiers or private data. Market streams are public and require no API key. Agents can only use allow-listed research tools and submit a proposal; only deterministic code may approve a paper order. No LLM has exchange order-placement credentials.


## Local setup, dashboard usage and WebSocket troubleshooting

For the complete Windows setup, dashboard feature tour, PowerShell health checks, WebSocket troubleshooting, test commands and safety notes, see [Local Development and Dashboard Guide](docs/LOCAL_DEVELOPMENT_AND_DASHBOARD_GUIDE.md).
