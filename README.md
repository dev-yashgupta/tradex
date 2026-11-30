# ORBIT — Multi-Agent Crypto Trading Research System

ORBIT is an agentic crypto-market research and **paper-trading** platform. Specialist AI agents investigate market conditions and produce structured trade proposals. A deterministic risk engine validates proposals before a paper executor simulates fills.

> **Safety:** This repository is configured for paper trading only. There is no live order-placement implementation. Never add exchange withdrawal permissions. Do not expose API secrets to agents or the frontend.

## Architecture

- **Orchestrator:** delegates analysis tasks and synthesizes agent outputs.
- **Market scanner:** consumes public Binance Spot ticker data and ranks eligible USDT pairs.
- **News agent:** optional DeepSeek-powered structured news analysis (provider key required).
- **Research agent:** optional Anthropic-powered counter-thesis analysis (provider key required).
- **Chief analyst:** Gemini-powered tool-using agent. All model IDs are configurable.
- **Risk guardian:** deterministic limits and proposal validation.
- **Paper executor:** records simulated trades only.
- **Persistence:** SQLite for agent runs, proposals, paper trades and event logs.
- **API/dashboard:** FastAPI backend and a small React/Vite interface.

No model training, local LLM, VPS, Docker, or paid database is required for development.

## Quick start (Windows 11)

### Backend

```powershell
cd backend
py -3.11 -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
# Edit .env and add GEMINI_API_KEY (optional for deterministic scanner mode)
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

### Frontend

Open a second terminal:

```powershell
cd frontend
npm install
npm run dev
```

Open http://localhost:5173. Backend docs: http://127.0.0.1:8000/docs.

## Provider configuration

Set keys in `backend/.env`:

- `GEMINI_API_KEY` — chief analyst/orchestrator.
- `DEEPSEEK_API_KEY` — news intelligence adapter (OpenAI-compatible endpoint).
- `ANTHROPIC_API_KEY` — independent research analyst.
- Model identifiers are configurable via `*_MODEL`. Confirm model access and current identifiers in each provider console before use.

The initial code uses Gemini's Google Gen AI SDK for structured generation. DeepSeek and Anthropic clients are optional; absent keys cause graceful provider-unavailable responses, not startup failure.

## Operating mode

- `TRADING_MODE=paper` is the only supported mode.
- `LIVE_TRADING_ENABLED=false` is enforced in settings and risk validation.
- The scanner uses public market data only.
- Paper orders are simulations; their fills do not represent guaranteed exchange execution.
- No Binance account/API secret is needed for public scanning.

## First development milestones

1. Verify Windows installation and API connectivity.
2. Add resilient Binance WebSocket market stream and reconnect/resync logic.
3. Add strategy backtesting with fees, spread and slippage.
4. Add order-book/funding/open-interest enrichment where available.
5. Add durable agent memory and dashboard event streaming.
6. Only consider live exchange integration after legal/account eligibility checks, security review, extensive testnet validation and explicit separate authorization.

## Testing

```powershell
cd backend
pytest
```

## Security

Never commit `.env`, API keys, exchange secrets, account identifiers or private data. Agent tool outputs are untrusted data. Agents can create proposals but cannot bypass risk validation or call exchange order endpoints.
