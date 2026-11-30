"""Tool-using Gemini chief agent and delegated specialist review."""
import asyncio
from app.config import settings
from app.agent_tools import build_tools
from app.providers import GeminiProvider, DeepSeekProvider, ClaudeProvider
from app.schemas import AgentMessage, MarketCandidate

SYSTEM_INSTRUCTION = """You are ORBIT, an autonomous crypto market research coordinator operating in FULL PAPER-TRADING mode.
Observe, plan, use only the supplied allow-listed tools, inspect evidence, delegate to specialist reports, evaluate risk and decide whether to submit at most ONE paper trade proposal.
You do not have exchange credentials. Never claim you placed a live order. Do not invent prices, news, indicators or on-chain events.
Only use the Spot market for proposals. Futures may be discussed but are research-only in this build.
A proposal is appropriate only when the current price, liquidity, recent candle evidence and risk/reward are coherent. If evidence is weak or uncertain, do not propose a trade.
Use get_risk_policy_tool before proposing. Use inspect_symbol_tool on candidate(s) before proposing. Your proposal will be checked by deterministic code; never try to bypass it.
Return a concise JSON-like final summary: market_regime, actions_taken, best_candidates, rejected_candidates, proposal_status, key_risks, next_review_minutes.
"""

class OrbitOrchestrator:
    async def _specialist_reviews(self, candidates: list[MarketCandidate]) -> list[AgentMessage]:
        compact = [c.model_dump() for c in candidates[:8]]
        tasks = []
        messages: list[AgentMessage] = []
        if settings.deepseek_api_key:
            prompt = ("Classify the supplied public market snapshot for volatility/liquidity/news-research priority. "
                      "Do not assert current news; none is supplied. Return JSON with risks and shortlist. Data: " + str(compact))
            tasks.append(("news_intelligence", DeepSeekProvider(), prompt))
        else:
            messages.append(AgentMessage(agent="news_intelligence",status="skipped",summary="DEEPSEEK_API_KEY not configured; no independent sentiment review."))
        if settings.anthropic_api_key:
            prompt = ("Act as a skeptical independent trading researcher. Challenge the apparent opportunities, "
                      "identify missing evidence and liquidity/volatility risks. Do not propose orders. Return concise JSON. Data: " + str(compact))
            tasks.append(("independent_research", ClaudeProvider(), prompt))
        else:
            messages.append(AgentMessage(agent="independent_research",status="skipped",summary="ANTHROPIC_API_KEY not configured; independent critique skipped."))
        async def call(name, provider, prompt):
            try:
                result = await provider.analyze(prompt)
                return AgentMessage(agent=name,status="ok",summary="Independent analysis completed.",data={"analysis":result})
            except Exception as exc:
                return AgentMessage(agent=name,status="error",summary=f"Provider unavailable: {type(exc).__name__}")
        if tasks:
            messages.extend(await asyncio.gather(*(call(*task) for task in tasks)))
        return messages

    async def run_cycle(self, candidates: list[MarketCandidate]) -> dict:
        specialist_messages = await self._specialist_reviews(candidates)
        pending: list[dict] = []
        if not settings.gemini_api_key:
            return {"status":"blocked","reason":"GEMINI_API_KEY is not configured; no autonomous proposal was created.",
                    "specialists":[m.model_dump(mode="json") for m in specialist_messages],"proposal":None}
        try:
            from google import genai
            from google.genai import types
            client = genai.Client(api_key=settings.gemini_api_key)
            tools = build_tools(pending)
            context = {
                "scanner_snapshot":[c.model_dump() for c in candidates[:12]],
                "specialist_reviews":[m.model_dump(mode="json") for m in specialist_messages],
                "instruction":"Run an autonomous investigation. Use tools to inspect relevant symbols and risk policy. Decide whether a paper trade proposal is justified."
            }
            def invoke():
                return client.models.generate_content(
                    model=settings.gemini_model,
                    contents=str(context),
                    config=types.GenerateContentConfig(
                        system_instruction=SYSTEM_INSTRUCTION,
                        tools=tools,
                        automatic_function_calling=types.AutomaticFunctionCallingConfig(maximum_remote_calls=6),
                        temperature=0.2,
                    ),
                )
            response = await asyncio.to_thread(invoke)
            summary = response.text or "Agent completed tool activity but returned no text summary."
            return {"status":"completed","summary":summary,
                    "tool_proposal":pending[0] if pending else None,
                    "tool_proposals_count":len(pending),
                    "specialists":[m.model_dump(mode="json") for m in specialist_messages]}
        except Exception as exc:
            return {"status":"error","reason":f"Gemini orchestration failed: {type(exc).__name__}",
                    "specialists":[m.model_dump(mode="json") for m in specialist_messages],"proposal":None}
