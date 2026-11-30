# TradeX / ORBIT — Multi-Agent Crypto Trading Research

ORBIT is an agentic crypto-market research and autonomous paper-trading platform. Specialist model providers review market evidence, a Gemini chief agent can call allow-listed market tools, and a deterministic risk guardian validates every proposal before a simulator records a paper position.

> Safety boundary: paper mode only. There is no authenticated exchange order client or live order-placement endpoint in this build. Futures are discoverable/research-only until a dedicated futures simulator is implemented. Never expose provider or exchange secrets to agents or the frontend.

## Agent team

- Chief orchestrator — Gemini 3.8 Flash: plans investigations, chooses allow-listed tools, examines evidence and may submit one paper proposal per cycle.
- Market context analyst — DeepSeek Flash: independently reviews liquidity, volume and volatility evidence. It does not claim to search news that has not been supplied.
- Independent reviewer — Claude Sonnet 5.5: challenges the trade thesis and identifies missing evidence and risks.
- Technical analysis — Python: computes deterministic candle/volume features; no model training.
- Risk guardian — Python: applies hard position-size, risk/reward, exposure, daily-loss and confidence gates.
- Paper executor — Python: simulates Spot buy entries, fees, slippage and stop/target exits.
- Persistent memory — SQLite: stores agent activity, proposed/accepted simulated trades and outcomes.

Models are configurable in backend/.env; verify model access and current identifiers in each provider console.

## Autonomous testing mode

- TRADING_MODE=paper and LIVE_TRADING_ENABLED=false are enforced.
- AUTONOMOUS_PAPER_ENABLED=true starts the autonomous research loop when the backend launches.
- AUTONOMOUS_INTERVAL_SECONDS=180 sets the research-cycle interval.
- PAPER_MONITOR_INTERVAL_SECONDS=3 controls simulated position monitoring.
- The scanner uses public Binance Spot market data. No Binance account/API secret is needed.
- The proposal tool checks the symbol and compares the proposed entry with a fresh ticker quote.
- Only one new Spot buy proposal may be accepted per cycle.
- Futures are analysis-only in this milestone; no leverage or futures order is simulated.
- Simulated results are approximations, not exchange fills. Fee and slippage assumptions are configurable.

## Quick start — Windows 11

### Backend

```powershell
cd backend
py -3.11 -m venv .venv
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

### Run tests

```powershell
cd backend
pytest
```

## Model routing

- Gemini 3.8 Flash: agent orchestration and function/tool use.
- DeepSeek Flash: low-cost market-context analysis.
- Claude Sonnet 5.5: independent thesis review.

Official model docs:
- https://ai.google.dev/gemini-api/docs/models
- https://api-docs.deepseek.com/quick_start/pricing/
- https://platform.claude.com/docs/en/models/overview

## Development roadmap

1. Verify installation, keys, agent tool calls and paper ledger.
2. Add Binance Spot and USD-M Futures WebSocket market streams with reconnect/resync.
3. Add Futures public market/funding research and a separately tested Futures paper simulator.
4. Implement 1m/5m scalping strategies and realistic backtesting with costs.
5. Add market-news/on-chain connectors and source-grounded research memory.
6. Add richer dashboard charts, agent trace inspection and model usage/cost tracking.
7. Consider live exchange connectivity only after jurisdiction/account checks, testnet, security review and separate explicit authorization.

## Security

Never commit .env, API keys, exchange secrets, account identifiers or private data. Agent tool output is untrusted. Agents can only use explicitly registered research tools and submit a proposal; only deterministic code may approve a paper order. No LLM has access to order-placement credentials.
