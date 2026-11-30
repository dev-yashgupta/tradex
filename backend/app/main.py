import asyncio
from contextlib import asynccontextmanager, suppress
from fastapi import FastAPI, Depends, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, desc
from app.config import settings
from app.db import init_db, get_session, SessionLocal, AgentRun, PaperOrder
from app.market import BinancePublicMarket, BinancePublicFuturesMarket
from app.autonomous import run_autonomous_cycle
from app.paper import execute_paper, monitor_open_paper_orders
from app.schemas import TradeProposal
from app.risk import validate_proposal
from app.streaming import MarketDataSupervisor

async def autonomous_worker():
    """Periodic autonomous market research and paper proposal cycle."""
    while True:
        try:
            async with SessionLocal() as session:
                await run_autonomous_cycle(session)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            try:
                async with SessionLocal() as session:
                    session.add(AgentRun(agent="autonomous_worker",status="error",summary=f"Cycle failed: {type(exc).__name__}"))
                    await session.commit()
            except Exception:
                pass
        await asyncio.sleep(max(60,settings.autonomous_interval_seconds))

async def paper_position_monitor():
    """Continuously monitor simulated Spot positions against their stop and target."""
    while True:
        try:
            async with SessionLocal() as session:
                await monitor_open_paper_orders(session)
        except asyncio.CancelledError:
            raise
        except Exception:
            pass
        await asyncio.sleep(max(2,settings.paper_monitor_interval_seconds))

@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    tasks=[]
    supervisor = MarketDataSupervisor() if settings.market_streaming_enabled else None
    app.state.market_hub = supervisor.hub if supervisor else None
    if supervisor:
        tasks.append(asyncio.create_task(supervisor.run(),name="orbit-market-data-supervisor"))
    if settings.autonomous_paper_enabled and settings.trading_mode=="paper" and not settings.live_trading_enabled:
        tasks.append(asyncio.create_task(autonomous_worker(),name="orbit-autonomous-paper-worker"))
        tasks.append(asyncio.create_task(paper_position_monitor(),name="orbit-paper-position-monitor"))
    app.state.background_tasks=tasks
    yield
    for task in tasks: task.cancel()
    for task in tasks:
        with suppress(asyncio.CancelledError):
            await task

app=FastAPI(title="TradeX / ORBIT Multi-Agent AI",version="0.5.0",lifespan=lifespan)
app.add_middleware(CORSMiddleware,allow_origins=[x.strip() for x in settings.cors_origins.split(",")],
                   allow_credentials=True,allow_methods=["*"],allow_headers=["*"])

@app.get("/api/health")
async def health():
    tasks=getattr(app.state,"background_tasks",[])
    return {"status":"ok","mode":"paper","autonomy":"full","autonomous_paper_enabled":settings.autonomous_paper_enabled,
            "market_streaming_enabled":settings.market_streaming_enabled,
            "live_trading_enabled":False,"workers_running":sum(not t.done() for t in tasks)}

@app.get("/api/config")
async def public_config():
    return {"mode":"paper","autonomy":"full","live_trading_enabled":False,
        "autonomous_paper_enabled":settings.autonomous_paper_enabled,
        "market_streaming_enabled":settings.market_streaming_enabled,
        "providers":{"gemini":bool(settings.gemini_api_key),"deepseek":bool(settings.deepseek_api_key),"anthropic":bool(settings.anthropic_api_key)},
        "models":{"orchestrator":settings.gemini_model,"market_analyst":settings.deepseek_model,"independent_reviewer":settings.anthropic_model},
        "risk":{"position_risk_pct":settings.max_position_risk_pct,"max_open_positions":settings.max_open_positions,
            "max_daily_loss_pct":settings.max_daily_loss_pct,"max_portfolio_exposure_pct":settings.max_portfolio_exposure_pct},
        "universe":{"quote_asset":settings.quote_asset,"min_quote_volume":settings.min_quote_volume_24h}}

@app.get("/api/market/stream/status")
async def market_stream_status():
    hub=getattr(app.state,"market_hub",None)
    return {"enabled":hub is not None,"feeds":hub.status_snapshot() if hub else []}

@app.websocket("/ws/market")
async def market_socket(websocket: WebSocket):
    hub=getattr(app.state,"market_hub",None)
    await websocket.accept()
    if hub is None:
        await websocket.send_json({"type":"feed_status","feed":"all","state":"disabled"})
        await websocket.close(code=1000)
        return
    queue=hub.subscribe()
    try:
        await websocket.send_json(hub.initial_snapshot())
        while True:
            try:
                event=await asyncio.wait_for(queue.get(),timeout=15)
            except asyncio.TimeoutError:
                await websocket.send_json({"type":"heartbeat","server_time":asyncio.get_running_loop().time()})
                continue
            await websocket.send_json(event)
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        hub.unsubscribe(queue)

@app.get("/api/market/scan")
async def market_scan():
    try:
        rows=await BinancePublicMarket().scan()
        return {"market":"spot","count":len(rows),"items":[x.model_dump() for x in rows]}
    except Exception as exc:
        raise HTTPException(502,f"Spot market data unavailable: {type(exc).__name__}")

@app.get("/api/market/futures/scan")
async def futures_market_scan():
    try:
        rows=await BinancePublicFuturesMarket().scan()
        return {"market":"usd_m_futures","research_only":True,"count":len(rows),"items":rows}
    except Exception as exc:
        raise HTTPException(502,f"Futures public market data unavailable: {type(exc).__name__}")

@app.post("/api/agents/run-cycle")
async def run_cycle(session: AsyncSession=Depends(get_session)):
    try:
        return await run_autonomous_cycle(session)
    except Exception as exc:
        raise HTTPException(502,f"Autonomous cycle failed: {type(exc).__name__}")

@app.post("/api/agents/investigate")
async def investigate(session: AsyncSession=Depends(get_session)):
    return await run_cycle(session)

@app.get("/api/agents/runs")
async def agent_runs(session: AsyncSession=Depends(get_session)):
    rows=(await session.execute(select(AgentRun).order_by(desc(AgentRun.id)).limit(50))).scalars().all()
    return [{"id":r.id,"agent":r.agent,"status":r.status,"summary":r.summary,"created_at":r.created_at} for r in rows]

@app.get("/api/paper/orders")
async def paper_orders(session: AsyncSession=Depends(get_session)):
    rows=(await session.execute(select(PaperOrder).order_by(desc(PaperOrder.id)).limit(100))).scalars().all()
    return [{"id":r.id,"symbol":r.symbol,"side":r.side,"market":r.market,"quantity":r.quantity,
        "entry_price":r.entry_price,"stop_loss":r.stop_loss,"take_profit":r.take_profit,"status":r.status,
        "exit_price":r.exit_price,"realized_pnl":r.realized_pnl,"fees_paid":r.fees_paid,
        "created_at":r.created_at,"closed_at":r.closed_at} for r in rows]

@app.get("/api/paper/portfolio")
async def paper_portfolio(session: AsyncSession=Depends(get_session)):
    rows=(await session.execute(select(PaperOrder))).scalars().all()
    realized=sum(float(r.realized_pnl or 0) for r in rows if r.status=="closed")
    opened=[r for r in rows if r.status=="open"]
    exposure=sum(r.entry_price*r.quantity for r in opened)
    equity=settings.paper_starting_balance+realized
    return {"starting_balance":settings.paper_starting_balance,"equity":round(equity,2),
        "available_balance":round(max(0,equity-exposure),2),"realized_pnl":round(realized,2),
        "open_positions":len(opened),"open_exposure":round(exposure,2),
        "fees_paid":round(sum(float(r.fees_paid or 0) for r in rows),4),"mode":"paper"}

@app.post("/api/paper/proposals")
async def paper_proposal(proposal: TradeProposal,session: AsyncSession=Depends(get_session)):
    orders=(await session.execute(select(PaperOrder).where(PaperOrder.status=="open"))).scalars().all()
    decision=validate_proposal(proposal,settings.paper_starting_balance,len(orders))
    if not decision.approved:
        return {"approved":False,"reasons":decision.reasons,"max_notional":decision.max_notional}
    order=await execute_paper(session,proposal,decision)
    return {"approved":True,"simulated":True,"order_id":order.id,"max_notional":decision.max_notional}

@app.get("/")
async def root():
    return {"name":"TradeX / ORBIT","docs":"/docs","mode":"paper","live_trading_enabled":False}
