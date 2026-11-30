# TradeX / ORBIT — Local Run and Dashboard Guide

This guide covers the Windows 11 development setup, the dashboard, the paper-trading controls, and the most common connection problems.

## 1. Requirements

- Windows 10/11
- Python 3.11 or newer
- Node.js 20 or newer (npm is included with Node.js)
- Internet access for public Binance market data and any AI providers you configure

The Binance public market feeds do not require an exchange API key. Gemini is required for the chief AI agent; DeepSeek and Anthropic are optional specialist providers.

## 2. First-time setup (recommended)

Open Command Prompt or PowerShell in the repository root (the folder containing `README.md`) and run:

```bat
scripts\setup_windows.bat
```

The script creates `backend\.venv`, installs backend and frontend dependencies, and creates `backend\.env` from `backend\.env.example` if it does not already exist.

Open `backend\.env` in a text editor and add your Gemini key:

```dotenv
GEMINI_API_KEY=your_gemini_api_key
```

DeepSeek and Anthropic keys can be added if you want their specialist reviews. Keep all keys in `backend\.env`; never put them in frontend files or commit them to Git.

For a first connection test, keep these safe defaults:

```dotenv
TRADING_MODE=paper
LIVE_TRADING_ENABLED=false
MARKET_STREAMING_ENABLED=true
AUTONOMOUS_PAPER_ENABLED=true
```

## 3. Start the application

From the repository root, run:

```bat
scripts\start_windows.bat
```

Two terminal windows should open: one for FastAPI and one for Vite. The dashboard opens at:

- Dashboard: http://127.0.0.1:5173
- API documentation: http://127.0.0.1:8000/docs
- Backend health: http://127.0.0.1:8000/api/health
- Market feed status: http://127.0.0.1:8000/api/market/stream/status

Leave both terminal windows running. Closing either server window stops that service.

### Start manually (alternative)

Backend terminal:

```powershell
cd backend
.\.venv\Scripts\Activate.ps1
python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Frontend terminal:

```powershell
cd frontend
npm run dev
```

Open http://127.0.0.1:5173.

## 4. Dashboard tour

The dashboard refreshes REST-backed panels periodically and uses the local `/ws/market` WebSocket for incremental public market events.

- **Overview and health:** backend status, worker status, market WebSocket state, active signals, and paper equity.
- **System controls:** Pause blocks new autonomous proposals; Resume re-enables research unless the kill switch is latched; Kill switch latches a block on new proposals. Reset requires the exact confirmation shown by the UI and leaves the system paused until Resume is selected.
- **Equity history and drawdown:** persisted portfolio snapshots. Incomplete marks are identified rather than silently treated as valid equity.
- **Market feed health:** Spot, Futures public book, Futures market stream, and watchlist status. A feed can be connected but stale if no recent events have arrived.
- **Agent workspace:** inspect agent activity and use **Run agent cycle now** to request a research cycle. Gemini is required for the chief agent; optional specialist agents are skipped when their keys are absent.
- **Provider usage and traces:** inspect calls, tokens, errors/timeouts, and estimated cost. Cost remains unknown until correct provider token rates are configured.
- **Scalping watch signals:** inspect deterministic indicator and order-flow evidence, including depth imbalance and depth age. These are research cues, not guaranteed predictions.
- **Spot opportunities / Futures research watchlist:** public market snapshots and live best-bid/best-ask data when streams are connected.
- **Simulated Futures positions:** review paper positions, leverage, mark prices, approximate liquidation estimates, P&L, and funding.
- **Backtesting lab:** run a historical single-strategy test or compare the supported strategies. Select a symbol, market, interval, and historical date range.
- **Walk-forward research:** run the multi-fold out-of-sample validation and review saved reports.
- **Recent order flow and agent activity:** inspect the latest streamed aggregate trades and the audit trail.

The application is a research and paper-trading system. It does not place live exchange orders. Futures liquidation and fills are simulator approximations, not exchange guarantees. Do not interpret backtest or paper results as evidence of future returns.

### Depth-aware paper entry requirements

ORBIT's autonomous worker waits for a new fresh signal that also has both sides of the top-20 order book. It does not start an AI cycle from candle/book signals alone when the depth feed is missing or stale.

The entry simulator walks asks for buys and bids for sells. It requires enough displayed quantity to fill the entire proposed size within the configured impact cap; partial liquidity is rejected rather than recorded as a full position. The simulator applies a latency age budget and configured adverse slippage, and checks that depth prices agree with the live best bid/ask.

Defaults (all configurable in `backend/.env`):

```dotenv
PAPER_EXECUTION_LATENCY_MS=100
PAPER_MAX_DEPTH_AGE_SECONDS=2
PAPER_MAX_DEPTH_IMPACT_BPS=8
```

These are simulation assumptions, not measured network latency or calibrated market impact. If the dashboard stays at **WAITING FOR SIGNAL**, check that the Spot/Futures public feeds are connected and that depth age is current. A no-trade decision remains valid.


## 5. Fix the WebSocket connection error

The browser connects to the Vite same-origin URL:

```text
ws://127.0.0.1:5173/ws/market
```

Vite must proxy that WebSocket upgrade to FastAPI on port 8000. The current `frontend/vite.config.ts` configures both `/api` and `/ws` proxies. After changing Vite configuration, restart the frontend terminal (stop with Ctrl+C, then run `npm run dev` again).

Check the backend first in PowerShell:

```powershell
Test-NetConnection 127.0.0.1 -Port 8000
Invoke-RestMethod http://127.0.0.1:8000/api/health
Invoke-RestMethod http://127.0.0.1:8000/api/market/stream/status
```

Expected:
- `TcpTestSucceeded : True`
- Health JSON with `status: ok` or `degraded`
- Stream status JSON with `enabled: true`

If port 8000 is unreachable, the backend is not running or failed during startup. Read the **ORBIT Backend** terminal, fix the first Python traceback/error, and restart it.

If health responds but stream status says `enabled: false`, check `MARKET_STREAMING_ENABLED=true` in `backend\.env` and restart FastAPI.

If the backend health and stream status work directly but the dashboard WebSocket fails:
1. Stop the Vite terminal with Ctrl+C.
2. Start it again with `cd frontend` then `npm run dev`.
3. Open the dashboard at exactly http://127.0.0.1:5173 (avoid mixing `localhost` and `127.0.0.1` while diagnosing).
4. Refresh the page and check the browser Network tab → WS → `/ws/market`. A successful handshake should show HTTP 101 Switching Protocols.

The dashboard now displays a connection diagnostic and links to backend health and market feed status when the socket fails. It retries transient disconnects automatically.

A successful browser-to-FastAPI WebSocket handshake does not mean Binance itself is connected. Check the four feed cards in **Market feed health** for the upstream Spot/Futures feed states and stale flags.

## 6. Validate the project

Backend tests:

```powershell
cd backend
.\.venv\Scripts\Activate.ps1
pytest
```

Frontend production build:

```powershell
cd frontend
npm install
npm run build
```

A successful frontend build checks TypeScript and bundles the Vite application. GitHub Actions runs backend tests and the frontend build on pushes and pull requests to `main`.

## 7. Stop the application

Press Ctrl+C in each server terminal, or close the two ORBIT terminal windows. The SQLite paper-trading database is stored locally in the backend working directory; keep it if you want to retain paper history.

## 8. Safety reminders

- Keep `TRADING_MODE=paper` and `LIVE_TRADING_ENABLED=false`.
- Never paste API keys into the browser, frontend source, screenshots, or GitHub issues.
- Public Binance market data does not need exchange credentials.
- Pause/Kill controls prevent new autonomous proposals; they do not erase paper positions or replace exchange-side controls.
- A signal, backtest, walk-forward report, or model opinion is not a promise of profit.

## 9. Signal-triggered autonomous research

With `AUTONOMOUS_PAPER_ENABLED=true`, `TRADING_MODE=paper`, and `LIVE_TRADING_ENABLED=false`, ORBIT now waits for a **new, fresh, actionable streaming signal** before starting an AI research cycle.

- On backend startup, the worker backfills recent closed 1-minute candles so the signal engine does not have to wait for 21 new live candles.
- The worker checks analytics every 2 seconds for a fresh signal fingerprint (market, symbol, direction, and latest closed-candle timestamp).
- The same signal fingerprint is not processed repeatedly.
- The default cooldown is 180 seconds between AI cycles. Configure `AUTONOMOUS_INTERVAL_SECONDS` in `backend\.env`; the worker enforces a minimum of 60 seconds.
- A model proposal still has to pass the independent fresh-signal check, executable bid/ask and exchange-rule checks, portfolio limits, and the database-backed Pause/Kill control before a paper position can be opened.
- If there is no fresh qualifying signal, the worker displays `WAITING FOR SIGNAL` and does not call the AI providers.
- Manual **Run agent cycle now** remains available for an operator-requested research cycle.

A signal triggers research, not an automatic guaranteed trade. A valid no-trade decision is normal. The system remains paper-only; no live exchange orders are sent.
