import asyncio
import json
import time
from datetime import datetime, timezone
from contextlib import asynccontextmanager, suppress
from fastapi import FastAPI, Depends, HTTPException, WebSocket, WebSocketDisconnect, Request
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, desc
from app.config import settings
from app.db import init_db, get_session, SessionLocal, AgentRun, PaperOrder, FuturesPaperPosition, BacktestRun, WalkForwardRun, AIAgentTrace, PortfolioSnapshot
from app.market import BinancePublicMarket, BinancePublicFuturesMarket
from app.autonomous import run_autonomous_cycle
from app.paper import execute_paper, monitor_open_paper_orders
from app.futures_execution import monitor_futures_paper_positions, futures_paper_portfolio
from app.schemas import TradeProposal
from app.risk import validate_proposal
from app.streaming import MarketDataSupervisor
from app.analytics import MarketAnalytics
from app.backtesting import fetch_klines, fetch_funding_history, run_backtest
from app.schemas import BacktestRequest, BacktestCompareRequest, WalkForwardRequest
from app.walk_forward import run_walk_forward
from app.exchange_rules import get_symbol_rules
from app.control import (get_system_control, control_snapshot, pause_system, resume_system, activate_kill_switch, reset_kill_switch)
from app.portfolio import get_paper_portfolio_snapshot, record_paper_equity_snapshot
from app.schemas import KillSwitchResetRequest





def _worker_status_update(name: str, state: str, **details):
    statuses = getattr(app.state, "worker_status", None)
    if statuses is None:
        statuses = {}
        app.state.worker_status = statuses
    now = datetime.now(timezone.utc).isoformat()
    item = statuses.setdefault(name, {
        "state": "starting", "consecutive_failures": 0,
        "last_attempt_at": None, "last_success_at": None,
        "last_failure_at": None, "last_error": None,
    })
    item["state"] = state
    item["updated_at"] = now
    if state == "running":
        item["last_attempt_at"] = now
    elif state == "ok":
        item["last_success_at"] = now
        item["last_attempt_at"] = now
        item["consecutive_failures"] = 0
        item["last_error"] = None
    elif state == "error":
        item["last_failure_at"] = now
        item["last_attempt_at"] = now
        item["consecutive_failures"] = int(item.get("consecutive_failures", 0)) + 1
        item["last_error"] = details.pop("error_type", "UnknownError")
    item.update(details)
    return dict(item)


def _compact_dashboard_signals(signals: list[dict]) -> list[dict]:
    """Expose signal summaries by default; raw depth levels are opt-in for API clients."""
    compact = []
    for item in signals:
        row = dict(item)
        features = dict(row.get("features") or {})
        features.pop("depth_bids", None)
        features.pop("depth_asks", None)
        row["features"] = features
        compact.append(row)
    return compact


def _is_dashboard_market_event(event: dict) -> bool:
    """Keep high-frequency raw depth snapshots on the backend analytics bus only."""
    return not (event.get("type") == "market_event" and event.get("kind") == "depth_snapshot")

def _signal_trigger_key(signals: list[dict]) -> tuple | None:
    """Stable identity for fresh actionable signals, keyed to their closed 1m candle."""
    entries = []
    for item in signals:
        features = item.get("features") or {}
        if item.get("signal_fresh") is not True or features.get("signal_fresh") is not True:
            continue
        candle_at = features.get("last_candle_at")
        depth_age = features.get("depth_age_seconds")
        depth_bids = features.get("depth_bids") or []
        depth_asks = features.get("depth_asks") or []
        if not candle_at or depth_age is None or not depth_bids or not depth_asks:
            continue
        if float(depth_age) + settings.paper_execution_latency_ms / 1000 > settings.paper_max_depth_age_seconds:
            continue
        entries.append((
            str(item.get("market") or ""),
            str(item.get("symbol") or ""),
            str(item.get("signal") or ""),
            str(candle_at),
        ))
    return tuple(sorted(set(entries))) or None


async def autonomous_worker(analytics: MarketAnalytics):
    """Run AI research only when a new fresh signal appears; enforce a cycle cooldown."""
    # Seed indicator history once so the first actionable signal does not require
    # waiting for 21 live one-minute candles after every backend restart.
    try:
        spot_rows = await BinancePublicMarket().scan(limit=settings.max_live_stream_symbols)
        futures_rows = await BinancePublicFuturesMarket().scan(limit=settings.max_live_stream_symbols)
        warmed = await analytics.warmup(
            [row.symbol for row in spot_rows],
            [row["symbol"] for row in futures_rows],
        )
        _worker_status_update("market_analytics_warmup", "ok", warmed_closed_candles=warmed)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        _worker_status_update("market_analytics_warmup", "error", error_type=type(exc).__name__)
    last_trigger_key = None
    last_attempt_at = 0.0
    poll_seconds = 2.0
    cooldown_seconds = max(60, settings.autonomous_interval_seconds)
    while True:
        try:
            signals = analytics.snapshot(include_inactive=False) if analytics else []
            trigger_key = _signal_trigger_key(signals)
            now = time.monotonic()
            if trigger_key and trigger_key != last_trigger_key and now - last_attempt_at >= cooldown_seconds:
                last_trigger_key = trigger_key
                last_attempt_at = now
                _worker_status_update(
                    "autonomous_worker", "running",
                    trigger="fresh_market_signal",
                    trigger_signal_count=len(signals),
                    trigger_symbols=sorted({item.get("symbol", "") for item in signals}),
                )
                async with SessionLocal() as session:
                    result = await run_autonomous_cycle(session, analytics)
                _worker_status_update(
                    "autonomous_worker", "ok",
                    last_cycle_status=str(result.get("status", "unknown")),
                    last_cycle_id=result.get("cycle_id"),
                    last_cycle_signal_count=len(signals),
                    last_cycle_execution=(result.get("execution") or {}).get("status", "no_trade"),
                )
            else:
                _worker_status_update(
                    "autonomous_worker", "waiting_for_signal",
                    fresh_signal_count=len(signals),
                    trigger="new_fresh_signal",
                    cooldown_seconds=cooldown_seconds,
                )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            # Permit a retry of this signal after the cooldown if the previous cycle crashed.
            last_trigger_key = None
            _worker_status_update("autonomous_worker", "error", error_type=type(exc).__name__)
            try:
                async with SessionLocal() as session:
                    session.add(AgentRun(agent="autonomous_worker",status="error",summary=f"Signal-triggered cycle failed: {type(exc).__name__}"))
                    await session.commit()
            except Exception:
                pass
        await asyncio.sleep(poll_seconds)


async def paper_position_monitor(analytics: MarketAnalytics):
    while True:
        _worker_status_update("paper_position_monitor", "running")
        try:
            async with SessionLocal() as session:
                spot_quotes = {
                    item["symbol"]: item.get("features", {})
                    for item in analytics.snapshot(market="spot", include_inactive=True)
                }
                spot_closed = await monitor_open_paper_orders(session, spot_quotes)
                futures_closed = await monitor_futures_paper_positions(session, analytics.market_event_snapshot())
                snapshot = await record_paper_equity_snapshot(session, analytics)
            _worker_status_update(
                "paper_position_monitor", "ok",
                spot_positions_closed=len(spot_closed),
                futures_positions_closed=len(futures_closed),
                portfolio_snapshot_recorded=bool(snapshot.get("recorded")),
                latest_portfolio_snapshot_id=snapshot.get("snapshot_id"),
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            _worker_status_update("paper_position_monitor", "error", error_type=type(exc).__name__)
        await asyncio.sleep(max(2,settings.paper_monitor_interval_seconds))


async def open_position_watchlist_worker(supervisor: MarketDataSupervisor):
    """Refresh priority subscriptions from the durable open-position ledger after restart."""
    while True:
        _worker_status_update("open_position_watchlist", "running")
        try:
            async with SessionLocal() as session:
                spot_symbols = (await session.execute(
                    select(PaperOrder.symbol).where(PaperOrder.status == "open").distinct()
                )).scalars().all()
                futures_symbols = (await session.execute(
                    select(FuturesPaperPosition.symbol).where(FuturesPaperPosition.status == "open").distinct()
                )).scalars().all()
                await supervisor.set_priority_symbols(list(spot_symbols), list(futures_symbols))
            _worker_status_update(
                "open_position_watchlist", "ok",
                pinned_spot_symbols=len(spot_symbols),
                pinned_futures_symbols=len(futures_symbols),
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            # Keep the worker alive; the normal volume-ranked watchlist still operates.
            _worker_status_update("open_position_watchlist", "error", error_type=type(exc).__name__)
        await asyncio.sleep(15)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    tasks = []
    supervisor = MarketDataSupervisor() if settings.market_streaming_enabled else None
    analytics = MarketAnalytics()
    app.state.market_hub = supervisor.hub if supervisor else None
    app.state.analytics = analytics
    app.state.worker_status = {}
    if supervisor:
        tasks.append(asyncio.create_task(supervisor.run(), name="orbit-market-data-supervisor"))
        tasks.append(asyncio.create_task(analytics.run(supervisor.hub), name="orbit-market-analytics"))
    if settings.trading_mode == "paper" and not settings.live_trading_enabled:
        # Open positions are monitored even when new autonomous research is disabled/paused.
        tasks.append(asyncio.create_task(paper_position_monitor(analytics), name="orbit-paper-position-monitor"))
        if supervisor:
            tasks.append(asyncio.create_task(
                open_position_watchlist_worker(supervisor), name="orbit-open-position-watchlist"
            ))
        if settings.autonomous_paper_enabled:
            tasks.append(asyncio.create_task(autonomous_worker(analytics), name="orbit-autonomous-paper-worker"))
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



@app.get("/api/system/control")
async def system_control_status(session: AsyncSession = Depends(get_session)):
    control = await get_system_control(session)
    return control_snapshot(control)


@app.post("/api/system/pause")
async def system_pause(session: AsyncSession = Depends(get_session)):
    return await pause_system(session, "Paused by operator from dashboard/API")


@app.post("/api/system/resume")
async def system_resume(session: AsyncSession = Depends(get_session)):
    try:
        return await resume_system(session)
    except ValueError as exc:
        raise HTTPException(409, str(exc))


@app.post("/api/system/kill-switch")
async def system_kill_switch(session: AsyncSession = Depends(get_session)):
    return await activate_kill_switch(session, "Latched kill switch activated by operator")


@app.post("/api/system/reset-kill-switch")
async def system_reset_kill_switch(
    request: KillSwitchResetRequest,
    session: AsyncSession = Depends(get_session),
):
    try:
        return await reset_kill_switch(session, request.confirmation)
    except ValueError as exc:
        raise HTTPException(400, str(exc))




@app.get("/api/ai/traces")
async def ai_agent_traces(
    limit: int = 50,
    cycle_id: str | None = None,
    session: AsyncSession = Depends(get_session),
):
    limit = max(1, min(limit, 250))
    statement = select(AIAgentTrace).order_by(desc(AIAgentTrace.id)).limit(limit)
    if cycle_id:
        statement = select(AIAgentTrace).where(
            AIAgentTrace.cycle_id == cycle_id
        ).order_by(desc(AIAgentTrace.id)).limit(limit)
    rows = (await session.execute(statement)).scalars().all()
    return [{
        "id": row.id, "cycle_id": row.cycle_id, "agent": row.agent,
        "provider": row.provider, "model": row.model, "status": row.status,
        "prompt_chars": row.prompt_chars, "duration_ms": row.duration_ms,
        "input_tokens": row.input_tokens, "output_tokens": row.output_tokens,
        "total_tokens": row.total_tokens, "estimated_cost_usd": row.estimated_cost_usd,
        "summary": row.summary, "error_type": row.error_type,
        "created_at": row.created_at,
    } for row in rows]


@app.get("/api/ai/usage")
async def ai_usage_summary(limit: int = 100, session: AsyncSession = Depends(get_session)):
    limit = max(1, min(limit, 1000))
    rows = (await session.execute(
        select(AIAgentTrace).order_by(desc(AIAgentTrace.id)).limit(limit)
    )).scalars().all()
    providers = {}
    for row in rows:
        item = providers.setdefault(row.provider, {
            "calls": 0, "successes": 0, "errors": 0, "timeouts": 0,
            "input_tokens": 0, "output_tokens": 0, "total_tokens": 0,
            "partial_cost_estimate_usd": 0.0, "known_cost_calls": 0,
            "duration_ms_total": 0,
        })
        item["calls"] += 1
        item["successes"] += int(row.status == "ok")
        item["errors"] += int(row.status == "error")
        item["timeouts"] += int(row.status == "timeout")
        item["input_tokens"] += int(row.input_tokens or 0)
        item["output_tokens"] += int(row.output_tokens or 0)
        item["total_tokens"] += int(row.total_tokens or 0)
        item["duration_ms_total"] += int(row.duration_ms or 0)
        if row.estimated_cost_usd is not None:
            item["partial_cost_estimate_usd"] += float(row.estimated_cost_usd)
            item["known_cost_calls"] += 1
    for item in providers.values():
        complete = item["calls"] > 0 and item["known_cost_calls"] == item["calls"]
        item["partial_cost_estimate_usd"] = (
            round(item["partial_cost_estimate_usd"], 8) if item["known_cost_calls"] else None
        )
        item["estimated_cost_usd"] = item["partial_cost_estimate_usd"] if complete else None
        item["avg_duration_ms"] = round(item["duration_ms_total"] / item["calls"]) if item["calls"] else 0
        item.pop("duration_ms_total", None)

    totals = {
        "calls": sum(x["calls"] for x in providers.values()),
        "successes": sum(x["successes"] for x in providers.values()),
        "errors": sum(x["errors"] for x in providers.values()),
        "timeouts": sum(x["timeouts"] for x in providers.values()),
        "input_tokens": sum(x["input_tokens"] for x in providers.values()),
        "output_tokens": sum(x["output_tokens"] for x in providers.values()),
        "total_tokens": sum(x["total_tokens"] for x in providers.values()),
    }
    known_cost_calls = sum(x["known_cost_calls"] for x in providers.values())
    partial_costs = [
        x["partial_cost_estimate_usd"] for x in providers.values()
        if x["partial_cost_estimate_usd"] is not None
    ]
    complete_cost = totals["calls"] > 0 and known_cost_calls == totals["calls"]
    totals["partial_cost_estimate_usd"] = round(sum(partial_costs), 8) if partial_costs else None
    totals["estimated_cost_usd"] = totals["partial_cost_estimate_usd"] if complete_cost else None
    return {
        "window_calls": limit, "returned_calls": totals["calls"],
        "max_agent_calls_per_cycle": settings.ai_max_agent_calls_per_cycle,
        "provider_timeout_seconds": settings.ai_provider_timeout_seconds,
        "cycle_timeout_seconds": settings.ai_cycle_timeout_seconds,
        "max_concurrent_calls": settings.ai_max_concurrent_calls,
        "cost_estimate_configured": complete_cost,
        "cost_estimate_partial": bool(partial_costs) and not complete_cost,
        "note": "A complete USD total requires current input/output rates and token usage for every returned call; otherwise only a partial subtotal is shown.",
        "totals": totals, "providers": providers,
    }



@app.get("/api/health")
async def health():
    tasks = getattr(app.state, "background_tasks", [])
    workers = {
        name: dict(value)
        for name, value in getattr(app.state, "worker_status", {}).items()
    }
    now = datetime.now(timezone.utc)
    for value in workers.values():
        last_success = value.get("last_success_at")
        if last_success:
            try:
                stamp = datetime.fromisoformat(last_success)
                value["last_success_age_seconds"] = round((now - stamp).total_seconds(), 1)
            except (TypeError, ValueError):
                value["last_success_age_seconds"] = None
        else:
            value["last_success_age_seconds"] = None
    degraded = any(int(value.get("consecutive_failures", 0)) > 0 for value in workers.values())
    return {
        "status": "degraded" if degraded else "ok",
        "mode": "paper", "autonomy": "full",
        "autonomous_paper_enabled": settings.autonomous_paper_enabled,
        "market_streaming_enabled": settings.market_streaming_enabled,
        "live_trading_enabled": False,
        "workers_running": sum(not task.done() for task in tasks),
        "worker_status": workers,
    }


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



@app.get("/api/market/filters/{market}/{symbol}")
async def market_symbol_filters(market: str, symbol: str):
    try:
        rules = await get_symbol_rules(market, symbol)
        return {
            "market": rules.market, "symbol": rules.symbol, "status": rules.status,
            "contract_type": rules.contract_type, "quantity_filter": rules.quantity_filter,
            "tick_size": str(rules.tick_size), "min_price": str(rules.min_price),
            "max_price": str(rules.max_price), "step_size": str(rules.step_size),
            "min_qty": str(rules.min_qty), "max_qty": str(rules.max_qty),
            "min_notional": str(rules.min_notional),
            "max_notional": str(rules.max_notional) if rules.max_notional is not None else None,
        }
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    except Exception as exc:
        raise HTTPException(502, f"Exchange symbol filter lookup failed: {type(exc).__name__}")


@app.get("/api/market/stream/status")
async def market_stream_status():
    hub = getattr(app.state, "market_hub", None)
    return {"enabled":hub is not None,"feeds":hub.status_snapshot() if hub else []}


@app.get("/api/market/signals")
async def market_signals(
    market: str | None = None,
    include_inactive: bool = False,
    include_depth_levels: bool = False,
):
    analytics = getattr(app.state, "analytics", None)
    if analytics is None:
        return {"enabled":False,"signals":[]}
    signals = analytics.snapshot(market=market,include_inactive=include_inactive)
    if not include_depth_levels:
        signals = _compact_dashboard_signals(signals)
    return {"enabled":True,"event_count":analytics.event_count,"signals":signals}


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
        initial = hub.initial_snapshot()
        initial["latest"] = [event for event in initial.get("latest", []) if _is_dashboard_market_event(event)]
        await websocket.send_json(initial)
        while True:
            try:
                event = await asyncio.wait_for(queue.get(), timeout=15)
            except asyncio.TimeoutError:
                await websocket.send_json({"type":"heartbeat","server_time":asyncio.get_running_loop().time()})
                continue
            if not _is_dashboard_market_event(event):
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
async def paper_portfolio(request: Request, session: AsyncSession=Depends(get_session)):
    return await get_paper_portfolio_snapshot(session, getattr(request.app.state, "analytics", None))



@app.get("/api/paper/portfolio/history")
async def paper_portfolio_history(
    limit: int = 1440,
    session: AsyncSession = Depends(get_session),
):
    limit = max(2, min(limit, 5000))
    rows = (await session.execute(
        select(PortfolioSnapshot).order_by(desc(PortfolioSnapshot.id)).limit(limit)
    )).scalars().all()
    rows = list(reversed(rows))
    points = [{
        "id": row.id, "created_at": row.created_at.isoformat(),
        "equity": row.equity, "available_balance": row.available_balance,
        "realized_pnl": row.realized_pnl, "unrealized_pnl": row.unrealized_pnl,
        "exposure_pct": row.exposure_pct, "daily_loss_pct": row.daily_loss_pct,
        "open_positions": row.open_positions, "marking_complete": row.marking_complete,
        "marking_warnings": json.loads(row.warnings_json or "[]"),
    } for row in rows]
    peak = 0.0
    max_drawdown = 0.0
    complete_count = 0
    for point in points:
        if not point["marking_complete"]:
            continue
        complete_count += 1
        equity = float(point["equity"])
        peak = max(peak, equity)
        if peak > 0:
            max_drawdown = max(max_drawdown, (peak - equity) / peak * 100)
    return {
        "snapshot_count": len(points),
        "complete_snapshot_count": complete_count,
        "incomplete_snapshot_count": len(points) - complete_count,
        "max_drawdown_pct": round(max_drawdown, 4),
        "points": points,
    }


@app.post("/api/paper/proposals")
async def paper_proposal(proposal: TradeProposal, session: AsyncSession=Depends(get_session)):
    # Prevent manual/API callers from bypassing the autonomous signal freshness gate.
    raise HTTPException(
        403,
        "Manual paper proposals are disabled. Trades must originate from the autonomous agent cycle and pass fresh-signal, quote, and independent risk checks.",
    )




BACKTEST_INTERVAL_MS = {
    "1m": 60_000, "3m": 180_000, "5m": 300_000, "15m": 900_000,
    "30m": 1_800_000, "1h": 3_600_000, "2h": 7_200_000, "4h": 14_400_000,
}


async def _execute_backtest(request: BacktestRequest, strategy: str, session: AsyncSession) -> dict:
    if not request.symbol.endswith("USDT"):
        raise HTTPException(422, "Only USDT pairs are supported in this backtest milestone.")
    if request.end_time_ms <= request.start_time_ms:
        raise HTTPException(422, "end_time_ms must be later than start_time_ms.")
    now_ms = int(time.time() * 1000)
    if request.end_time_ms > now_ms:
        raise HTTPException(422, "Backtest end time must be in the past.")
    max_window = BACKTEST_INTERVAL_MS[request.interval] * 20_000
    if request.end_time_ms - request.start_time_ms > max_window:
        raise HTTPException(422, f"Selected interval is limited to 20,000 candles ({request.interval}).")
    if request.market == "spot" and request.leverage != 1:
        raise HTTPException(422, "Spot backtests must use 1x leverage.")

    try:
        candles = await fetch_klines(
            request.market, request.symbol, request.interval,
            request.start_time_ms, request.end_time_ms, max_candles=20_000,
        )
        # Exclude any still-forming candle to avoid intrabar lookahead.
        candles = [c for c in candles if int(c["close_time"]) < now_ms]
        if len(candles) < 30:
            raise HTTPException(422, f"Only {len(candles)} closed candles returned; at least 30 are required.")
        funding = []
        funding_cap_warning = None
        if request.market == "futures":
            funding = await fetch_funding_history(
                request.symbol, request.start_time_ms, request.end_time_ms, max_records=2_000,
            )
            if len(funding) >= 2_000:
                funding_cap_warning = "Funding history reached the 2,000-record research cap; the full period may not be covered."
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(502, f"Historical market data request failed: {type(exc).__name__}")

    split_index = max(23, min(len(candles) - 1, int(len(candles) * request.train_fraction)))
    split_timestamp = int(candles[split_index]["open_time"])
    fee = request.fee_rate
    if fee is None:
        fee = settings.paper_fee_rate if request.market == "spot" else settings.paper_futures_fee_rate

    try:
        result = await asyncio.to_thread(
            run_backtest, candles,
            market=request.market, strategy=strategy, symbol=request.symbol,
            interval=request.interval, starting_balance=request.starting_balance,
            fee_rate=fee, slippage_bps=request.slippage_bps,
            risk_per_trade_pct=request.risk_per_trade_pct,
            max_exposure_pct=request.max_exposure_pct, stop_pct=request.stop_pct,
            take_profit_rr=request.take_profit_rr, leverage=request.leverage,
            funding_records=funding, split_timestamp_ms=split_timestamp,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc))

    result["funding_record_count"] = len(funding)
    result["funding_history_warning"] = funding_cap_warning
    result["data_source"] = "Binance public REST klines and (Futures only) funding history"
    result["data_is_live"] = False
    result["backtest_notice"] = "Historical simulation only; does not predict future returns."
    record = BacktestRun(
        symbol=request.symbol, market=request.market, strategy=strategy, interval=request.interval,
        status="completed", request_json=json.dumps(request.model_dump()),
        result_json=json.dumps(result),
    )
    session.add(record)
    await session.commit()
    await session.refresh(record)
    return {"backtest_id": record.id, **result}


@app.post("/api/backtests/run")
async def create_backtest(request: BacktestRequest, session: AsyncSession = Depends(get_session)):
    return await _execute_backtest(request, request.strategy, session)


@app.post("/api/backtests/compare")
async def compare_backtests(request: BacktestCompareRequest, session: AsyncSession = Depends(get_session)):
    results = []
    for strategy in dict.fromkeys(request.strategies):
        results.append(await _execute_backtest(request, strategy, session))
    comparison = [{
        "backtest_id": item["backtest_id"], "strategy": item["strategy"],
        "total_trades": item["metrics"]["total_trades"],
        "win_rate_pct": item["metrics"]["win_rate_pct"],
        "profit_factor": item["metrics"]["profit_factor"],
        "net_profit": item["metrics"]["net_profit"],
        "return_pct": item["metrics"]["return_pct"],
        "max_drawdown_pct": item["metrics"]["max_drawdown_pct"],
        "out_of_sample": item["out_of_sample_metrics"],
    } for item in results]
    # Do not declare a "best" strategy automatically: users should inspect sample size and OOS metrics.
    return {"comparison": comparison, "reports": results,
            "ranking_note": "Compare out-of-sample results, sample size, drawdown and costs; no strategy is selected automatically."}


@app.get("/api/backtests/recent")
async def recent_backtests(limit: int = 20, session: AsyncSession = Depends(get_session)):
    limit = max(1, min(limit, 100))
    rows = (await session.execute(
        select(BacktestRun).order_by(desc(BacktestRun.id)).limit(limit)
    )).scalars().all()
    return [{
        "id": row.id, "symbol": row.symbol, "market": row.market, "strategy": row.strategy,
        "interval": row.interval, "status": row.status, "created_at": row.created_at,
        "metrics": json.loads(row.result_json).get("metrics", {}),
        "out_of_sample_metrics": json.loads(row.result_json).get("out_of_sample_metrics"),
    } for row in rows]


@app.post("/api/backtests/walk-forward")
async def create_walk_forward(request: WalkForwardRequest, session: AsyncSession = Depends(get_session)):
    if not request.symbol.endswith("USDT"):
        raise HTTPException(422, "Only USDT pairs are supported.")
    if request.end_time_ms <= request.start_time_ms:
        raise HTTPException(422, "end_time_ms must be later than start_time_ms.")
    now_ms = int(time.time() * 1000)
    if request.end_time_ms > now_ms:
        raise HTTPException(422, "Walk-forward end time must be in the past.")
    max_window = BACKTEST_INTERVAL_MS[request.interval] * 20_000
    if request.end_time_ms - request.start_time_ms > max_window:
        raise HTTPException(422, f"Selected interval is limited to 20,000 candles ({request.interval}).")
    if request.market == "spot" and request.leverage != 1:
        raise HTTPException(422, "Spot walk-forward research must use 1x leverage.")
    if request.market == "futures" and request.leverage > settings.paper_futures_max_leverage:
        raise HTTPException(422, "Requested leverage exceeds configured paper research maximum.")

    try:
        candles = await fetch_klines(
            request.market, request.symbol, request.interval,
            request.start_time_ms, request.end_time_ms, max_candles=20_000,
        )
        candles = [c for c in candles if int(c["close_time"]) < now_ms]
        if len(candles) < 100:
            raise HTTPException(422, f"Only {len(candles)} closed candles returned; at least 100 are required.")
        funding = []
        funding_warning = None
        fee = request.fee_rate
        if fee is None:
            fee = settings.paper_fee_rate if request.market == "spot" else settings.paper_futures_fee_rate
        if request.market == "futures":
            funding = await fetch_funding_history(
                request.symbol, request.start_time_ms, request.end_time_ms, max_records=2_000,
            )
            if len(funding) >= 2_000:
                funding_warning = "Historical funding reached the 2,000-record cap; settlement coverage may be incomplete."
        result = await asyncio.to_thread(
            run_walk_forward, candles,
            market=request.market, symbol=request.symbol, interval=request.interval,
            strategies=request.strategies, folds=request.folds,
            initial_train_fraction=request.initial_train_fraction,
            starting_balance=request.starting_balance, fee_rate=fee,
            slippage_bps=request.slippage_bps, risk_per_trade_pct=request.risk_per_trade_pct,
            max_exposure_pct=request.max_exposure_pct, leverage=request.leverage,
            stop_pct_grid=request.stop_pct_grid, take_profit_rr_grid=request.take_profit_rr_grid,
            funding_records=funding, minimum_training_trades=request.minimum_training_trades,
        )
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    except Exception as exc:
        raise HTTPException(502, f"Walk-forward market data or simulation failed: {type(exc).__name__}")

    result["funding_record_count"] = len(funding)
    result["funding_history_warning"] = funding_warning
    result["data_source"] = "Binance public REST klines and (Futures only) funding history"
    result["data_is_live"] = False
    result["research_notice"] = "Walk-forward research only. No strategy is automatically promoted or executed."
    record = WalkForwardRun(
        symbol=request.symbol, market=request.market, interval=request.interval, status="completed",
        request_json=json.dumps(request.model_dump()), result_json=json.dumps(result),
    )
    session.add(record)
    await session.commit()
    await session.refresh(record)
    return {"walk_forward_id": record.id, **result}


@app.get("/api/backtests/walk-forward/recent")
async def recent_walk_forward(limit: int = 20, session: AsyncSession = Depends(get_session)):
    limit = max(1, min(limit, 100))
    rows = (await session.execute(
        select(WalkForwardRun).order_by(desc(WalkForwardRun.id)).limit(limit)
    )).scalars().all()
    return [{
        "id": row.id, "symbol": row.symbol, "market": row.market, "interval": row.interval,
        "status": row.status, "created_at": row.created_at,
        "tested_fold_count": json.loads(row.result_json).get("tested_fold_count", 0),
        "out_of_sample_positive_fold_ratio": json.loads(row.result_json).get("out_of_sample_positive_fold_ratio", 0),
        "aggregate_metrics": json.loads(row.result_json).get("aggregate_out_of_sample_metrics", {}),
    } for row in rows]


@app.get("/api/backtests/walk-forward/{walk_forward_id}")
async def get_walk_forward(walk_forward_id: int, session: AsyncSession = Depends(get_session)):
    row = await session.get(WalkForwardRun, walk_forward_id)
    if row is None:
        raise HTTPException(404, "Walk-forward report not found.")
    return {"id": row.id, "created_at": row.created_at,
            "request": json.loads(row.request_json), "result": json.loads(row.result_json)}


@app.get("/api/backtests/{backtest_id}")
async def get_backtest(backtest_id: int, session: AsyncSession = Depends(get_session)):
    row = await session.get(BacktestRun, backtest_id)
    if row is None:
        raise HTTPException(404, "Backtest report not found.")
    return {"id": row.id, "created_at": row.created_at,
        "request": json.loads(row.request_json), "result": json.loads(row.result_json)}


@app.get("/")
async def root():
    return {"name":"TradeX / ORBIT","docs":"/docs","mode":"paper","live_trading_enabled":False}
