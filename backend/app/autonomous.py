"""Autonomous research -> multi-agent review -> Gemini proposal -> deterministic paper risk gate."""
from datetime import datetime, timezone
from sqlalchemy import select, desc
from sqlalchemy.ext.asyncio import AsyncSession
from app.config import settings
from app.db import AgentRun, PaperOrder
from app.market import BinancePublicMarket, BinancePublicFuturesMarket
from app.orchestrator import OrbitOrchestrator
from app.schemas import TradeProposal
from app.risk import validate_proposal
from app.paper import execute_paper

async def run_autonomous_cycle(session: AsyncSession) -> dict:
    if settings.trading_mode!="paper" or settings.live_trading_enabled:
        return {"status":"blocked","reason":"This build permits paper mode only."}
    candidates=await BinancePublicMarket().scan()
    try:
        futures_candidates=await BinancePublicFuturesMarket().scan()
        futures_error=None
    except Exception as exc:
        futures_candidates=[]
        futures_error=type(exc).__name__
    session.add(AgentRun(agent="market_scanner",status="ok",summary=f"Ranked {len(candidates)} liquid Binance Spot USDT markets."))
    session.add(AgentRun(agent="futures_market_scanner",status="ok" if futures_candidates else "unavailable",
        summary=f"Found {len(futures_candidates)} liquid USD-M USDT contracts." if futures_candidates else f"Futures public data unavailable: {futures_error or 'no qualified contracts'}"))
    prior_runs=(await session.execute(select(AgentRun).order_by(desc(AgentRun.id)).limit(12))).scalars().all()
    prior_orders=(await session.execute(select(PaperOrder).order_by(desc(PaperOrder.id)).limit(8))).scalars().all()
    memory=[{"agent":r.agent,"status":r.status,"summary":r.summary} for r in reversed(prior_runs)]
    memory.extend([{"type":"paper_trade","symbol":o.symbol,"side":o.side,"status":o.status,
        "entry":o.entry_price,"exit":o.exit_price,"realized_pnl":o.realized_pnl} for o in prior_orders])
    result=await OrbitOrchestrator().run_cycle(candidates,futures_candidates,memory)
    for item in result.get("specialists",[]):
        session.add(AgentRun(agent=item.get("agent","specialist"),status=item.get("status","error"),summary=item.get("summary","")))
    session.add(AgentRun(agent="chief_orchestrator",status=result.get("status","unknown"),
        summary=(result.get("summary") or result.get("reason") or "Cycle completed")[:2000]))
    closed_orders=(await session.execute(select(PaperOrder).where(PaperOrder.status=="closed"))).scalars().all()
    open_orders=(await session.execute(select(PaperOrder).where(PaperOrder.status=="open"))).scalars().all()
    realized_total=sum(float(order.realized_pnl or 0) for order in closed_orders)
    equity=max(0,settings.paper_starting_balance+realized_total)
    open_notional=sum(order.entry_price*order.quantity for order in open_orders)
    available_balance=max(0,equity-open_notional)
    exposure_pct=(open_notional/equity*100) if equity else 100
    today=datetime.now(timezone.utc).date()
    daily_realized=sum(float(order.realized_pnl or 0) for order in closed_orders
        if order.closed_at and order.closed_at.date()==today)
    daily_loss_pct=max(0,-daily_realized)/max(equity,1)*100
    raw=result.get("tool_proposal")
    if raw:
        try:
            proposal=TradeProposal.model_validate(raw)
            decision=validate_proposal(proposal,available_balance,len(open_orders),
                current_daily_loss_pct=daily_loss_pct,current_exposure_pct=exposure_pct,portfolio_equity=equity)
            if decision.approved:
                order=await execute_paper(session,proposal,decision)
                result["execution"]={"status":"paper_order_created","order_id":order.id,"symbol":order.symbol,
                    "entry_price":order.entry_price}
                session.add(AgentRun(agent="risk_guardian",status="approved",summary=f"Approved paper proposal {proposal.symbol}."))
                session.add(AgentRun(agent="paper_executor",status="simulated",summary=f"Created simulated Spot buy for {proposal.symbol}."))
            else:
                result["execution"]={"status":"rejected","reasons":decision.reasons}
                session.add(AgentRun(agent="risk_guardian",status="rejected",summary="; ".join(decision.reasons)[:2000]))
        except Exception as exc:
            result["execution"]={"status":"invalid_proposal","reason":type(exc).__name__}
            session.add(AgentRun(agent="risk_guardian",status="error",summary=f"Proposal validation failed: {type(exc).__name__}"))
    else:
        result["execution"]={"status":"no_trade","reason":"The agent did not submit a proposal; no-trade is a valid decision."}
    await session.commit()
    result["candidate_count"]=len(candidates)
    result["futures_candidate_count"]=len(futures_candidates)
    result["futures_data_error"]=futures_error
    result["paper_portfolio"]={"equity":round(equity,2),"available_balance":round(available_balance,2),
        "open_positions":len(open_orders),"exposure_pct":round(exposure_pct,3),"daily_loss_pct":round(daily_loss_pct,4)}
    result["mode"]="autonomous_paper"
    return result
