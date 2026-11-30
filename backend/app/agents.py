import json
from app.providers import GeminiProvider, DeepSeekProvider, ClaudeProvider
from app.schemas import MarketCandidate, AgentMessage

class AgentTeam:
    """Small, explicit multi-agent coordinator. Model outputs are advisory, never executable."""
    async def investigate(self, candidates: list[MarketCandidate]) -> list[AgentMessage]:
        if not candidates:
            return [AgentMessage(agent="orchestrator", status="skipped", summary="No market candidates passed scanner filters.")]
        top = [c.model_dump() for c in candidates[:8]]
        payload = json.dumps(top, separators=(",", ":"))
        results: list[AgentMessage] = []

        async def call(name, provider, prompt):
            try:
                text = await provider.analyze(prompt)
                results.append(AgentMessage(agent=name, status="ok", summary="Analysis completed.", data={"response": text}))
            except Exception as exc:
                # Do not leak secrets or provider request details into logs.
                results.append(AgentMessage(agent=name, status="error", summary=f"Provider unavailable: {type(exc).__name__}"))

        import asyncio
        tasks = []
        if GeminiProvider:
            tasks.append(call("chief_orchestrator", GeminiProvider(),
                "You are ORBIT's chief market-research agent. Analyze this public market snapshot. Do not give executable orders. Return JSON with market_regime, watchlist, risks, next_research_tasks, confidence, and evidence limitations. Data: " + payload))
        if True:
            from app.config import settings
            if settings.deepseek_api_key:
                tasks.append(call("news_intelligence", DeepSeekProvider(),
                    "Classify these market candidates for news-research priority. Do not invent news or events; state when no news evidence is supplied. Return JSON. Candidates: " + payload))
            else:
                results.append(AgentMessage(agent="news_intelligence", status="skipped", summary="DEEPSEEK_API_KEY not configured."))
            if settings.anthropic_api_key:
                tasks.append(call("independent_research", ClaudeProvider(),
                    "Act as an independent skeptical analyst. Identify risks, missing evidence, liquidity and volatility caveats. Do not issue trade instructions. Return JSON. Candidates: " + payload))
            else:
                results.append(AgentMessage(agent="independent_research", status="skipped", summary="ANTHROPIC_API_KEY not configured."))
        if tasks:
            await asyncio.gather(*tasks)
        return results
