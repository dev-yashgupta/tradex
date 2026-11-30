# ORBIT agent design and safety contract

## Autonomy mode
The enabled testing mode is **fully autonomous paper trading**. Agents may independently investigate markets, invoke allow-listed tools and submit at most one proposal per cycle. Every proposal is validated by deterministic Python before a simulator records a paper position.

## Agent roles
- Chief orchestrator: Gemini; plans investigation, calls market tools and chooses whether to propose a trade.
- Market context analyst: DeepSeek; reviews liquid-market and streaming feature snapshots.
- Independent reviewer: Claude; challenges the strategy thesis and identifies missing evidence/costs.
- Technical analytics: Python; consumes Spot/Futures WebSocket events and produces 1m scalping features.
- Risk guardian: deterministic Python only; cannot be overruled by an LLM.
- Spot paper executor: simulates long-only spot entries, fees/slippage and exits.
- Futures paper executor: simulates isolated linear USD-M long/short positions up to configured leverage using mark price, funding, fees and approximate liquidation.

## Required loop
Observe live market -> score 1m features -> find fresh watch signals -> plan research -> inspect Spot/Futures snapshot -> delegate specialist review -> synthesize evidence -> optionally create one paper proposal -> deterministic risk validation -> paper execution -> monitor mark/price exits and funding -> persist outcome and audit trail -> evaluate.

## Tool boundaries
- AI tools are explicitly allow-listed read-only market/research functions plus proposal creation.
- Proposal tools require a fresh matching live signal and a fresh exchange quote/mark price.
- The Futures paper tool cannot call an exchange order endpoint.
- Never expose API credentials to agent context or model tools.
- No model can change configured risk constraints.

## Futures simulator limitations
- Isolated linear USD-M approximation only.
- Fixed maintenance-margin rate (default 0.5%); no tier-specific maintenance amount.
- No cross margin, hedge-mode offsets, collateral haircuts, ADL or exchange liquidation engine.
- Funding is simulated once per observed next-funding timestamp.
- See backend/docs/FUTURES_PAPER_MODEL.md for assumptions.
- Never describe the estimated liquidation price as Binance-exact.

## Fail-closed rules
- Provider failure, invalid output, stale data, insufficient closed candles, missing order-book spread or no signal means no new proposal.
- No trade is a correct autonomous result.
- Futures positions must not be opened when initial margin, risk budget, notional exposure, leverage, stop-loss or reward/risk constraints fail.
- Stale/missing mark-price feed is a monitoring failure and must never be treated as evidence of safety.
- Live exchange orders remain disabled. Do not add live execution through a model tool.
