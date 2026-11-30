# ORBIT agent design and safety contract

## Autonomy mode
The default and only enabled execution mode in this repository is **fully autonomous paper trading**. Agents may independently research markets and create paper proposals. Every proposal must pass the deterministic risk guardian before it is inserted as a simulated paper order.

## Agent roles
- Chief orchestrator: Gemini 3.8 Flash; plans investigations, chooses approved read-only tools and summarizes results.
- News intelligence: DeepSeek Flash; classifies supplied news/context. It must not invent sources or facts.
- Independent researcher: Claude Sonnet 5.5; challenges the thesis and records counterarguments.
- Technical analyst: deterministic Python indicators and market-data calculations.
- Risk guardian: deterministic Python only. It is not an LLM and cannot be overruled by an agent.
- Paper executor: simulation only. There are no exchange order endpoints in the first milestone.

## Tool boundaries
AI tools are allow-listed read-only market/research tools plus proposal creation. The paper proposal tool checks symbol, current price, order size, stop/target relationship and risk budgets. Do not expose API credentials to tools or prompts.

## Required loop
Observe market -> plan research -> call tools -> delegate specialist review -> synthesize evidence -> create paper proposal only when evidence is sufficient -> deterministic risk validation -> simulated execution -> persist audit trail -> evaluate outcomes.

## Fail-closed rules
- If the model/provider is unavailable, skip AI-dependent action and log the failure.
- Invalid JSON, stale prices, missing evidence, risk rejection or risk-engine errors must result in no simulated order.
- A futures proposal is research-only until a separately tested futures simulator exists.
- Do not add live execution through a model tool.
