import json
from contextlib import asynccontextmanager
from fastapi import FastAPI, Depends, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, desc
from app.config import settings
from app.db import init_db, get_session, AgentRun, PaperOrder
from app.market import BinancePublicMarket
from app.agents import AgentTeam
from app.schemas import TradeProposal
from app.risk import validate_proposal
from app.paper import execute_paper

@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    yield

app = FastAPI(title="ORBIT Multi-Agent Trading Research", version="0.1.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=[x.strip() for x in settings.cors_origins.split(",")],
                   allow_credentials=True, allow_methods=["*"], allow_headers=["*"])

@app.get("/api/health")
async def health():
    return {"status":"ok", "mode":settings.trading_mode, "live_trading_enabled":False}

@app.get("/api/config")
async def public_config():
    return {"mode":"paper", "live_trading_enabled":False,
            "providers":{"gemini":bool(settings.gemini_api_key),"deepseek":bool(settings.deepseek_api_key),
                         "anthropic":bool(settings.anthropic_api_key)},
            "universe":{"quote_asset":settings.quote_asset,"min_quote_volume":settings.min_quote_volume_24h}}

@app.get("/api/market/scan")
async def market_scan():
    try:
        rows = await BinancePublicMarket().scan()
        return {"count":len(rows),"items":[x.model_dump() for x in rows]}
    except Exception as exc:
        raise HTTPException(502, f"Market data unavailable: {type(exc).__name__}")

@app.post("/api/agents/investigate")
async def investigate(session: AsyncSession = Depends(get_session)):
    try:
        candidates = await BinancePublicMarket().scan()
        messages = await AgentTeam().investigate(candidates)
        for message in messages:
            session.add(AgentRun(agent=message.agent,status=message.status,summary=message.summary))
        await session.commit()
        return {"candidate_count":len(candidates),"agents":[m.model_dump(mode="json") for m in messages]}
    except Exception as exc:
        raise HTTPException(502, f"Investigation failed: {type(exc).__name__}")

@app.get("/api/agents/runs")
async def agent_runs(session: AsyncSession = Depends(get_session)):
    rows = (await session.execute(select(AgentRun).order_by(desc(AgentRun.id)).limit(50))).scalars().all()
    return [{"id":r.id,"agent":r.agent,"status":r.status,"summary":r.summary,"created_at":r.created_at} for r in rows]

@app.get("/api/paper/orders")
async def paper_orders(session: AsyncSession = Depends(get_session)):
    rows = (await session.execute(select(PaperOrder).order_by(desc(PaperOrder.id)).limit(100))).scalars().all()
    return [{"id":r.id,"symbol":r.symbol,"side":r.side,"quantity":r.quantity,"entry_price":r.entry_price,
             "stop_loss":r.stop_loss,"take_profit":r.take_profit,"status":r.status} for r in rows]

@app.post("/api/paper/proposals")
async def paper_proposal(proposal: TradeProposal, session: AsyncSession = Depends(get_session)):
    # This endpoint is intentionally a paper-only simulator, not an exchange client.
    orders = (await session.execute(select(PaperOrder).where(PaperOrder.status=="open"))).scalars().all()
    decision = validate_proposal(proposal, settings.paper_starting_balance, len(orders))
    if not decision.approved:
        return {"approved":False,"reasons":decision.reasons,"max_notional":decision.max_notional}
    order = await execute_paper(session, proposal, decision)
    return {"approved":True,"simulated":True,"order_id":order.id,"max_notional":decision.max_notional}

@app.get("/")
async def root():
    return {"name":"ORBIT","docs":"/docs","mode":"paper"}
