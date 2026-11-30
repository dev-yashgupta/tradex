import asyncio
from contextlib import asynccontextmanager, suppress
from fastapi import FastAPI, Depends, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, desc
from app.config import settings
from app.db import init_db, get_session, SessionLocal, AgentRun, PaperOrder, FuturesPaperPosition
from app.market import BinancePublicMarket, BinancePublicFuturesMarket
from app.autonomous import run_autonomous_cycle
from app.paper import execute_paper, monitor_open_paper_orders
from app.futures_execution import monitor_futures_paper_positions, futures_paper_portfolio
from app.schemas import TradeProposal
from app.risk import validate_proposal
from app.streaming import MarketDataSupervisor
from app.analytics import MarketAnalytics


async def autonomous_worker(analytics: MarketAnalytics):
    while True:
        try:
            async with SessionLocal() as session:
                await run_autonomous_cycle(session, analytics)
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


async def paper_position_monitor(analytics: MarketAnalytics):
    while True:
        try:
            async with SessionLocal() as session:
                await monitor_open_paper_orders(session)
                await monitor_futures_paper_positions(session, analytics.market_event_snapshot())
        except asyncio.CancelledError:
            raise
        except Exception:
            pass
        await asyncio.sleep(max(2,settings.paper_monitor_interval_seconds))


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    tasks = []
    supervisor = MarketDataSupervisor() if settings.market_streaming_enabled else None
    analytics = MarketAnalytics()
    app.state.market_hub = supervisor.hub if supervisor else None
    app.state.analytics = analytics
    if supervisor:
        tasks.append(asyncio.create_task(supervisor.run(), name="orbit-market-data-supervisor"))
        tasks.append(asyncio.create_task(analytics.run(supervisor.hub), name="orbit-market-analytics"))
    if settings.autonomous_paper_enabled and settings.trading_mode == "paper" and not settings.live_trading_enabled:
        tasks.append(asyncio.create_task(autonomous_worker(analytics), name="orbit-autonomous-paper-worker"))
        tasks.append(asyncio.create_task(paper_position_monitor(analytics), name="orbit-paper-position-monitor"))
    app.state.background_tasks = tasks
    yield
    for task in tasks:
        task.cancel()
    for task in tasks:
        with suppress(asyncio.CancelledError):
            await task


app = FastAPI(title="TradeX / ORBIT Multi-Agent AI", version="0.6.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=[x.strip() for x in settings.cors_origins.split(",")],
                   allow_credentials=True, allow_methods=["*"], allow_headers=["*"])


@app.get("/api/health")
async def health():
    tasks = getattr(app.state, "background_tasks", [])
    return {"status":"ok","mode":"paper","autonomy":"full","autonomous_paper_enabled":settings.autonomous_paper_enabled,
            "market_streaming_enabled":settings.market_streaming_enabled,"live_trading_enabled":False,
            "workers_running":sum(not t.done() for t in tasks)}


@app.get("/api/config")
async def public_config():
    return {"mode":"paper","autonomy":"full","live_trading_enabled":False,
        "autonomous_paper_enabled":settings.autonomous_paper_enabled,"market_streaming_enabled":settings.market_streaming_enabled,
        "providers":{"gemini":bool(settings.gemini_api_key),"deepseek":bool(settings.deepseek_api_key),"anthropic":bool(settings.anthropic_api_key)},
        "models":{"orchestrator":settings.gemini_model,"market_analyst":settings.deepseek_model,"independent_reviewer":settings.anthropic_model},
        "risk":{"position_risk_pct":settings.max_position_risk_pct,"max_open_positions":settings.max_open_positions,
            "max_daily_loss_pct":settings.max_daily_loss_pct,"max_portfolio_exposure_pct":settings.max_portfolio_exposure_pct,
            "futures_max_leverage":settings.paper_futures_max_leverage,
            "futures_maintenance_margin_rate_approx":settings.paper_futures_maintenance_margin_rate},
        "universe":{"quote_asset":settings.quote_asset,"min_quote_volume":settings.min_quote_volume_24h}}


@app.get("/api/market/stream/status")
async def market_stream_status():
    hub = getattr(app.state, "market_hub", None)
    return {"enabled":hub is not None,"feeds":hub.status_snapshot() if hub else []}


@app.get("/api/market/signals")
async def market_signals(market: str | None = None, include_inactive: bool = False):
    analytics = getattr(app.state, "analytics", None)
    if analytics is None:
        return {"enabled":False,"signals":[]}
    return {"enabled":True,"event_count":analytics.event_count,
            "signals":analytics.snapshot(market=market,include_inactive=include_inactive)}


@app.websocket("/ws/market")
async def market_socket(websocket: WebSocket):
    hub = getattr(app.state, "market_hub", None)
    await websocket.accept()
    if hub is None:
        await websocket.send_json({"type":"feed_status","feed":"all","state":"disabled"})
        await websocket.close(code=1000)
        return
    queue = hub.subscribe()
    try:
        await websocket.send_json(hub.initial_snapshot())
        while True:
            try:
                event = await asyncio.wait_for(queue.get(), timeout=15)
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
        rows = await BinancePublicMarket().scan()
        return {"market":"spot","count":len(rows),"items":[x.model_dump() for x in rows]}
    except Exception as exc:
        raise HTTPException(502,f"Spot market data unavailable: {type(exc).__name__}")


@app.get("/api/market/futures/scan")
async def futures_market_scan():
    try:
        rows = await BinancePublicFuturesMarket().scan()
        return {"market":"usd_m_futures","count":len(rows),"items":rows}
    except Exception as exc:
        raise HTTPException(502,f"Futures public market data unavailable: {type(exc).__name__}")


@app.post("/api/agents/run-cycle")
async def run_cycle(session: AsyncSession=Depends(get_session)):
    try:
        return await run_autonomous_cycle(session, getattr(app.state,"analytics",None))
    except Exception as exc:
        raise HTTPException(502,f"Autonomous cycle failed: {type(exc).__name__}")


@app.post("/api/agents/investigate")
async def investigate(session: AsyncSession=Depends(get_session)):
    return await run_cycle(session)


@app.get("/api/agents/runs")
async def agent_runs(session: AsyncSession=Depends(get_session)):
    rows = (await session.execute(select(AgentRun).order_by(desc(AgentRun.id)).limit(50))).scalars().all()
    return [{"id":r.id,"agent":r.agent,"status":r.status,"summary":r.summary,"created_at":r.created_at} for r in rows]


@app.get("/api/paper/orders")
async def paper_orders(session: AsyncSession=Depends(get_session)):
    rows = (await session.execute(select(PaperOrder).order_by(desc(PaperOrder.id)).limit(100))).scalars().all()
    return [{"id":r.id,"symbol":r.symbol,"side":r.side,"market":r.market,"quantity":r.quantity,
        "entry_price":r.entry_price,"stop_loss":r.stop_loss,"take_profit":r.take_profit,"status":r.status,
        "exit_price":r.exit_price,"realized_pnl":r.realized_pnl,"fees_paid":r.fees_paid,
        "created_at":r.created_at,"closed_at":r.closed_at} for r in rows]


@app.get("/api/paper/futures/positions")
async def futures_paper_positions(session: AsyncSession=Depends(get_session)):
    rows = (await session.execute(select(FuturesPaperPosition).order_by(desc(FuturesPaperPosition.id)).limit(100))).scalars().all()
    return [{"id":p.id,"symbol":p.symbol,"side":p.side,"quantity":p.quantity,"leverage":p.leverage,
        "entry_price":p.entry_price,"mark_price":p.mark_price,"stop_loss":p.stop_loss,
        "take_profit":p.take_profit,"initial_margin":p.initial_margin,
        "estimated_liquidation_price":p.estimated_liquidation_price,
        "maintenance_margin_rate_approx":p.maintenance_margin_rate,
        "unrealized_pnl":p.unrealized_pnl,"realized_pnl":p.realized_pnl,"fees_paid":p.fees_paid,
        "funding_cashflow":p.funding_paid,"funding_rate":p.funding_rate,
        "status":p.status,"exit_reason":p.exit_reason,"created_at":p.created_at,"closed_at":p.closed_at}
        for p in rows]


@app.get("/api/paper/futures/portfolio")
async def futures_portfolio(session: AsyncSession=Depends(get_session)):
    return await futures_paper_portfolio(session)


@app.get("/api/paper/portfolio")
async def paper_portfolio(session: AsyncSession=Depends(get_session)):
    rows = (await session.execute(select(PaperOrder))).scalars().all()
    spot_realized = sum(float(r.realized_pnl or 0) for r in rows if r.status == "closed")
    spot_open = [r for r in rows if r.status == "open"]
    futures = await futures_paper_portfolio(session)
    spot_exposure = sum(r.entry_price * r.quantity for r in spot_open)
    equity = settings.paper_starting_balance + spot_realized + futures["realized_pnl"]
    return {"starting_balance":settings.paper_starting_balance,"equity":round(equity,2),
        "available_balance":round(max(0,equity-spot_exposure-futures["margin_used"]),2),
        "realized_pnl":round(spot_realized+futures["realized_pnl"],2),
        "unrealized_futures_pnl":futures["unrealized_pnl"],
        "open_positions":len(spot_open)+futures["open_positions"],
        "spot_open_exposure":round(spot_exposure,2),"futures_open_notional":futures["open_notional"],
        "futures_margin_used":futures["margin_used"],
        "fees_paid":round(sum(float(r.fees_paid or 0) for r in rows)+futures["fees_paid"],4),
        "funding_cashflow":futures["funding_cashflow"],"mode":"paper"}


@app.post("/api/paper/proposals")
async def paper_proposal(proposal: TradeProposal,session: AsyncSession=Depends(get_session)):
    if proposal.market == "futures":
        raise HTTPException(400,"Use the autonomous Futures paper proposal tool; manual Futures proposal route is disabled.")
    orders = (await session.execute(select(PaperOrder).where(PaperOrder.status == "open"))).scalars().all()
    decision = validate_proposal(proposal,settings.paper_starting_balance,len(orders))
    if not decision.approved:
        return {"approved":False,"reasons":decision.reasons,"max_notional":decision.max_notional}
    order = await execute_paper(session,proposal,decision)
    return {"approved":True,"simulated":True,"order_id":order.id,"max_notional":decision.max_notional}


@app.get("/")
async def root():
    return {"name":"TradeX / ORBIT","docs":"/docs","mode":"paper","live_trading_enabled":False}
