import asyncio
from contextlib import asynccontextmanager, suppress
from fastapi import FastAPI, Depends, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, desc
from app.config import settings
from app.db import init_db, get_session, SessionLocal, AgentRun, PaperOrder
from app.market import BinancePublicMarket
from app.autonomous import run_autonomous_cycle
from app.schemas import TradeProposal
from app.risk import validate_proposal
from app.paper import execute_paper

async def autonomous_worker():
    """Background loop: fully autonomous paper mode only."""
    while True:
        try:
            async with SessionLocal() as session:
                await run_autonomous_cycle(session)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            # Persist a safe, non-secret error. Worker remains alive after transient failures.
            try:
                async with SessionLocal() as session:
                    session.add(AgentRun(agent="autonomous_worker",status="error",
                        summary=f"Cycle failed: {type(exc).__name__}"))
                    await session.commit()
            except Exception:
                pass
        await asyncio.sleep(max(60, settings.autonomous_interval_seconds))

@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    worker = None
    if settings.autonomous_paper_enabled and settings.trading_mode == "paper" and not settings.live_trading_enabled:
        worker = asyncio.create_task(autonomous_worker(), name="orbit-autonomous-paper-worker")
    app.state.autonomous_worker = worker
    yield
    if worker:
        worker.cancel()
        with suppress(asyncio.CancelledError):
            await worker

app = FastAPI(title="TradeX / ORBIT Multi-Agent AI", version="0.2.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=[x.strip() for x in settings.cors_origins.split(",")],
                   allow_credentials=True, allow_methods=["*"], allow_headers=["*"])

@app.get("/api/health")
async def health():
    return {"status":"ok","mode":"paper","autonomous_paper_enabled":settings.autonomous_paper_enabled,
            "live_trading_enabled":False,"worker_running":bool(getattr(app.state,"autonomous_worker",None))}

@app.get("/api/config")
async def public_config():
    return {"mode":"paper","autonomy":"full","live_trading_enabled":False,
            "autonomous_paper_enabled":settings.autonomous_paper_enabled,
            "providers":{"gemini":bool(settings.gemini_api_key),"deepseek":bool(settings.deepseek_api_key),
                         "anthropic":bool(settings.anthropic_api_key)},
            "models":{"orchestrator":settings.gemini_model,"market_analyst":settings.deepseek_model,
                      "independent_reviewer":settings.anthropic_model},
            "universe":{"quote_asset":settings.quote_asset,"min_quote_volume":settings.min_quote_volume_24h}}

@app.get("/api/market/scan")
async def market_scan():
    try:
        rows = await BinancePublicMarket().scan()
        return {"count":len(rows),"items":[x.model_dump() for x in rows]}
    except Exception as exc:
        raise HTTPException(502,f"Market data unavailable: {type(exc).__name__}")

@app.post("/api/agents/run-cycle")
async def run_cycle(session: AsyncSession = Depends(get_session)):
    try:
        return await run_autonomous_cycle(session)
    except Exception as exc:
        raise HTTPException(502,f"Autonomous cycle failed: {type(exc).__name__}")

@app.post("/api/agents/investigate")
async def investigate(session: AsyncSession = Depends(get_session)):
    # Backwards-compatible endpoint; now runs the full autonomous research/paper cycle.
    return await run_cycle(session)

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
    orders = (await session.execute(select(PaperOrder).where(PaperOrder.status=="open"))).scalars().all()
    decision = validate_proposal(proposal,settings.paper_starting_balance,len(orders))
    if not decision.approved:
        return {"approved":False,"reasons":decision.reasons,"max_notional":decision.max_notional}
    order = await execute_paper(session,proposal,decision)
    return {"approved":True,"simulated":True,"order_id":order.id,"max_notional":decision.max_notional}

@app.get("/")
async def root():
    return {"name":"TradeX / ORBIT","docs":"/docs","mode":"paper","live_trading_enabled":False}
