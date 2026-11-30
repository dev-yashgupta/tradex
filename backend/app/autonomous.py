"""Autonomous research -> multi-agent review -> Gemini proposal -> deterministic paper risk gate."""
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.config import settings
from app.db import AgentRun, PaperOrder
from app.market import BinancePublicMarket
from app.orchestrator import OrbitOrchestrator
from app.schemas import TradeProposal
from app.risk import validate_proposal
from app.paper import execute_paper

async def run_autonomous_cycle(session: AsyncSession) -> dict:
    if settings.trading_mode != "paper" or settings.live_trading_enabled:
        return {"status":"blocked","reason":"This build permits paper mode only."}
    candidates = await BinancePublicMarket().scan()
    session.add(AgentRun(agent="market_scanner",status="ok",summary=f"Ranked {len(candidates)} liquid Binance Spot USDT markets."))
    result = await OrbitOrchestrator().run_cycle(candidates)
    for item in result.get("specialists", []):
        session.add(AgentRun(agent=item.get("agent","specialist"),status=item.get("status","error"),summary=item.get("summary","")))
    session.add(AgentRun(agent="chief_orchestrator",status=result.get("status","unknown"),
                         summary=(result.get("summary") or result.get("reason") or "Cycle completed")[:2000]))
    raw = result.get("tool_proposal")
    if raw:
        try:
            proposal = TradeProposal.model_validate(raw)
            open_orders = (await session.execute(select(PaperOrder).where(PaperOrder.status=="open"))).scalars().all()
            decision = validate_proposal(proposal,settings.paper_starting_balance,len(open_orders))
            if decision.approved:
                order = await execute_paper(session,proposal,decision)
                result["execution"]={"status":"paper_order_created","order_id":order.id,"symbol":order.symbol}
                session.add(AgentRun(agent="risk_guardian",status="approved",summary=f"Approved paper proposal {proposal.symbol}."))
                session.add(AgentRun(agent="paper_executor",status="simulated",summary=f"Created simulated {proposal.side} entry for {proposal.symbol}."))
            else:
                result["execution"]={"status":"rejected","reasons":decision.reasons}
                session.add(AgentRun(agent="risk_guardian",status="rejected",summary="; ".join(decision.reasons)[:2000]))
        except Exception as exc:
            result["execution"]={"status":"invalid_proposal","reason":type(exc).__name__}
            session.add(AgentRun(agent="risk_guardian",status="error",summary=f"Proposal validation failed: {type(exc).__name__}"))
    else:
        result["execution"]={"status":"no_trade","reason":"The agent did not submit a proposal; no-trade is a valid decision."}
    await session.commit()
    result["candidate_count"] = len(candidates)
    result["mode"] = "autonomous_paper"
    return result
