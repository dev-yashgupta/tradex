"""Autonomous scan -> live-signal review -> model investigation -> deterministic risk -> paper execution."""
from datetime import datetime, timezone
import json
import asyncio
import uuid
from sqlalchemy import select, desc
from sqlalchemy.ext.asyncio import AsyncSession
from app.config import settings
from app.db import AgentRun, PaperOrder, FuturesPaperPosition, BacktestRun, WalkForwardRun, AIAgentTrace
from app.market import BinancePublicMarket, BinancePublicFuturesMarket
from app.orchestrator import OrbitOrchestrator
from app.schemas import TradeProposal
from app.risk import validate_proposal
from app.paper import execute_paper
from app.execution import adverse_fill_price
from app.exchange_rules import get_symbol_rules, normalize_paper_order
from app.futures_execution import validate_and_size_futures, open_futures_paper_position
from app.control import get_system_control, control_snapshot, acquire_entry_permit


async def run_autonomous_cycle(session: AsyncSession, analytics=None) -> dict:
    if settings.trading_mode != "paper" or settings.live_trading_enabled:
        return {"status": "blocked", "reason": "This build permits paper mode only."}

    control = await get_system_control(session)
    control_state = control_snapshot(control)
    if control_state["kill_switch"]:
        return {"status": "kill_switch_active", "reason": control_state["reason"],
                "control": control_state, "new_entries_allowed": False}
    if control_state["paused"]:
        return {"status": "paused", "reason": control_state["reason"],
                "control": control_state, "new_entries_allowed": False}

    # End the control-read transaction before any network/model calls. In SQLite a
    # long-lived read snapshot can delay an operator Pause/Kill writer.
    await session.rollback()

    candidates = await BinancePublicMarket().scan()
    try:
        futures_candidates = await BinancePublicFuturesMarket().scan()
        futures_error = None
    except Exception as exc:
        futures_candidates, futures_error = [], type(exc).__name__

    warmed_candles = 0
    if analytics:
        try:
            warmed_candles = await analytics.warmup(
                [x.symbol for x in candidates],
                [x["symbol"] for x in futures_candidates],
            )
        except Exception:
            warmed_candles = 0
    live_signals = analytics.snapshot(include_inactive=False) if analytics else []
    session.add(AgentRun(agent="market_scanner", status="ok",
        summary=f"Ranked {len(candidates)} liquid Binance Spot USDT markets."))
    session.add(AgentRun(agent="futures_market_scanner", status="ok" if futures_candidates else "unavailable",
        summary=f"Found {len(futures_candidates)} liquid USD-M USDT contracts." if futures_candidates
        else f"Futures public data unavailable: {futures_error or 'no qualified contracts'}"))
    session.add(AgentRun(agent="scalping_analytics", status="ok" if live_signals else "no_signal",
        summary=f"Backfilled {warmed_candles} closed 1m candles; reviewed {len(live_signals)} fresh live watch signals."))

    prior_runs = (await session.execute(select(AgentRun).order_by(desc(AgentRun.id)).limit(12))).scalars().all()
    prior_spot = (await session.execute(select(PaperOrder).order_by(desc(PaperOrder.id)).limit(8))).scalars().all()
    prior_futures = (await session.execute(select(FuturesPaperPosition).order_by(desc(FuturesPaperPosition.id)).limit(8))).scalars().all()
    prior_backtests = (await session.execute(select(BacktestRun).order_by(desc(BacktestRun.id)).limit(5))).scalars().all()
    prior_walk_forward = (await session.execute(select(WalkForwardRun).order_by(desc(WalkForwardRun.id)).limit(5))).scalars().all()
    memory = [{"agent": r.agent, "status": r.status, "summary": r.summary} for r in reversed(prior_runs)]
    memory.extend([{"type": "spot_paper_trade", "symbol": o.symbol, "side": o.side, "status": o.status,
        "entry": o.entry_price, "exit": o.exit_price, "realized_pnl": o.realized_pnl} for o in prior_spot])
    memory.extend([{"type": "futures_paper_trade", "symbol": p.symbol, "side": p.side, "status": p.status,
        "leverage": p.leverage, "entry": p.entry_price, "exit": p.exit_price,
        "realized_pnl": p.realized_pnl, "funding_cashflow": p.funding_paid} for p in prior_futures])
    for backtest in prior_backtests:
        try:
            report = json.loads(backtest.result_json)
            memory.append({"type": "historical_backtest", "symbol": backtest.symbol,
                "market": backtest.market, "strategy": backtest.strategy, "interval": backtest.interval,
                "metrics": report.get("metrics", {}), "out_of_sample_metrics": report.get("out_of_sample_metrics")})
        except (TypeError, ValueError):
            continue
    for research in prior_walk_forward:
        try:
            report = json.loads(research.result_json)
            memory.append({"type": "walk_forward_validation", "symbol": research.symbol,
                "market": research.market, "interval": research.interval,
                "tested_folds": report.get("tested_fold_count", 0),
                "positive_oos_fold_ratio": report.get("out_of_sample_positive_fold_ratio", 0),
                "oos_metrics": report.get("aggregate_out_of_sample_metrics", {}),
                "status": "research_only_not_promoted"})
        except (TypeError, ValueError):
            continue

    # Persist scanner events and release the database transaction before the
    # external AI providers run.
    await session.commit()

    try:
        result = await asyncio.wait_for(
            OrbitOrchestrator().run_cycle(candidates, futures_candidates, memory, live_signals),
            timeout=settings.ai_cycle_timeout_seconds,
        )
    except asyncio.TimeoutError:
        result = {
            "status": "cycle_timeout",
            "cycle_id": str(uuid.uuid4()),
            "reason": "AI cycle exceeded the configured wall-clock budget; no proposal was accepted.",
            "tool_proposal": None,
            "agent_traces": [{
                "agent": "orchestrator_cycle", "provider": "internal", "model": "timeout_guard",
                "status": "timeout", "prompt_chars": 0,
                "duration_ms": int(settings.ai_cycle_timeout_seconds * 1000),
                "input_tokens": None, "output_tokens": None, "total_tokens": None,
                "estimated_cost_usd": None, "summary": "AI cycle wall-clock timeout",
                "error_type": "TimeoutError", "request_id": None,
            }],
            "ai_usage": {"agent_calls": 0, "max_agent_calls": settings.ai_max_agent_calls_per_cycle,
                "input_tokens": 0, "output_tokens": 0, "total_tokens": 0,
                "estimated_cost_usd": None, "cost_estimate_configured": False},
        }

    trace_cycle_id = result.get("cycle_id") or str(uuid.uuid4())
    for trace in result.get("agent_traces", []):
        session.add(AIAgentTrace(
            cycle_id=trace_cycle_id,
            agent=str(trace.get("agent", "unknown"))[:80],
            provider=str(trace.get("provider", "unknown"))[:40],
            model=str(trace.get("model", "unknown"))[:120],
            status=str(trace.get("status", "unknown"))[:20],
            prompt_chars=int(trace.get("prompt_chars") or 0),
            duration_ms=int(trace.get("duration_ms") or 0),
            input_tokens=trace.get("input_tokens"),
            output_tokens=trace.get("output_tokens"),
            total_tokens=trace.get("total_tokens"),
            estimated_cost_usd=trace.get("estimated_cost_usd"),
            summary=str(trace.get("summary") or "")[:500],
            error_type=str(trace.get("error_type") or "")[:100],
            request_id=str(trace.get("request_id"))[:120] if trace.get("request_id") else None,
        ))
    result["cycle_id"] = trace_cycle_id

    for item in result.get("specialists", []):
        session.add(AgentRun(agent=item.get("agent", "specialist"), status=item.get("status", "error"),
                             summary=item.get("summary", "")))
    session.add(AgentRun(agent="chief_orchestrator", status=result.get("status", "unknown"),
        summary=(result.get("summary") or result.get("reason") or "Cycle completed")[:2000]))
    # Commit trace and AI audit records before reading the portfolio ledger.
    await session.commit()

    closed_spot = (await session.execute(select(PaperOrder).where(PaperOrder.status == "closed"))).scalars().all()
    open_spot = (await session.execute(select(PaperOrder).where(PaperOrder.status == "open"))).scalars().all()
    closed_futures = (await session.execute(select(FuturesPaperPosition).where(FuturesPaperPosition.status != "open"))).scalars().all()
    open_futures = (await session.execute(select(FuturesPaperPosition).where(FuturesPaperPosition.status == "open"))).scalars().all()

    spot_realized = sum(float(o.realized_pnl or 0) for o in closed_spot)
    futures_realized = sum(float(p.realized_pnl or 0) for p in closed_futures)
    equity = max(0.0, settings.paper_starting_balance + spot_realized + futures_realized)
    spot_notional = sum(o.entry_price * o.quantity for o in open_spot)
    spot_open_fees = sum(float(o.fees_paid or 0) for o in open_spot)
    futures_notional = sum(p.entry_price * p.quantity for p in open_futures)
    futures_margin = sum(p.initial_margin for p in open_futures)
    futures_unrealized = sum(float(p.unrealized_pnl or 0) + float(p.funding_paid or 0) for p in open_futures)
    futures_open_fees = sum(float(p.fees_paid or 0) for p in open_futures)
    equity = max(0.0, equity + futures_unrealized - futures_open_fees - spot_open_fees)
    available_balance = max(0.0, equity - spot_notional - futures_margin)
    exposure_notional = spot_notional + futures_notional
    exposure_pct = exposure_notional / equity * 100 if equity else 100
    open_count = len(open_spot) + len(open_futures)

    today = datetime.now(timezone.utc).date()
    daily_spot = sum(float(o.realized_pnl or 0) for o in closed_spot
        if o.closed_at and o.closed_at.date() == today)
    daily_futures = sum(float(p.realized_pnl or 0) for p in closed_futures
        if p.closed_at and p.closed_at.date() == today)
    daily_loss_pct = max(0.0, -(daily_spot + daily_futures + futures_unrealized - spot_open_fees - futures_open_fees)) / max(equity, 1) * 100

    raw = result.get("tool_proposal")
    if raw:
        try:
            proposal = TradeProposal.model_validate(raw)
            # Independent post-model gate: require the signal still be live and re-fetch the
            # current exchange quote/mark immediately before the paper fill.
            if analytics is None:
                raise ValueError("Live analytics unavailable; refusing paper proposal.")
            signal_market = "futures_market" if proposal.market == "futures" else "spot"
            direction = "long" if proposal.side == "buy" else "short"
            current_signals = analytics.snapshot(market=signal_market)
            matching = next((item for item in current_signals
                if item.get("symbol") == proposal.symbol
                and item.get("signal") == f"{direction}_watch"
                and item.get("signal_fresh") is True), None)
            if matching is None:
                raise ValueError("Signal expired or no longer matches the proposed direction; no paper position opened.")
            signal_features = matching.get("features") or {}
            if not signal_features.get("signal_fresh") or float(signal_features.get("spread_bps") or 999999) > settings.max_scalp_spread_bps:
                raise ValueError("Fresh spread/order-book validation failed; no paper position opened.")
            # Use executable BBO, not last-trade/mark price, for simulated entry.
            execution_quote = float(
                signal_features.get("best_ask" if proposal.side == "buy" else "best_bid") or 0
            )
            if execution_quote <= 0:
                raise ValueError("Fresh executable best bid/ask is unavailable; no paper position opened.")

            if proposal.market == "futures":
                current_mark = await BinancePublicFuturesMarket().get_mark_price(proposal.symbol)
                mark_deviation = abs(execution_quote - current_mark) / current_mark * 100
                if mark_deviation > settings.max_proposal_price_deviation_pct:
                    raise ValueError("Futures best bid/ask diverges from fresh mark price; no paper position opened.")
            else:
                last_price = await BinancePublicMarket().get_last_price(proposal.symbol)
                quote_deviation = abs(execution_quote - last_price) / last_price * 100
                if quote_deviation > settings.max_proposal_price_deviation_pct:
                    raise ValueError("Spot best bid/ask diverges from fresh public ticker; no paper position opened.")

            price_deviation_pct = abs(proposal.entry_price - execution_quote) / execution_quote * 100
            if price_deviation_pct > settings.max_proposal_price_deviation_pct:
                raise ValueError("Market quote moved beyond the allowed proposal deviation; no paper position opened.")
            simulated_fill = adverse_fill_price(
                execution_quote, proposal.side, settings.paper_slippage_bps,
            )
            symbol_rules = await get_symbol_rules(proposal.market, proposal.symbol)
            normalized = normalize_paper_order(
                symbol_rules, side=proposal.side, entry_price=simulated_fill,
                quantity=proposal.quantity, stop_loss=proposal.stop_loss,
                take_profit=proposal.take_profit,
            )
            proposal = proposal.model_copy(update={
                "entry_price": float(normalized.entry_price),
                "quantity": float(normalized.quantity),
                "stop_loss": float(normalized.stop_loss),
                "take_profit": float(normalized.take_profit),
            })
            result["normalized_order"] = {
                "quantity": str(normalized.quantity),
                "entry_price": str(normalized.entry_price),
                "reference_best_bid": str(signal_features.get("best_bid")),
                "reference_best_ask": str(signal_features.get("best_ask")),
                "stop_loss": str(normalized.stop_loss),
                "take_profit": str(normalized.take_profit),
                "notional": str(normalized.notional),
                "quantity_filter": symbol_rules.quantity_filter,
                "tick_size": str(symbol_rules.tick_size),
                "step_size": str(symbol_rules.step_size),
                "minimum_notional": str(symbol_rules.min_notional),
            }
            if proposal.market == "futures":
                direction = "long" if proposal.side == "buy" else "short"
                risk = validate_and_size_futures(
                    side=direction, entry_price=proposal.entry_price, stop_loss=proposal.stop_loss,
                    take_profit=proposal.take_profit, quantity=proposal.quantity, leverage=proposal.leverage,
                    available_balance=available_balance, open_positions=open_count,
                    current_exposure=exposure_notional, equity=equity, confidence=proposal.confidence,
                    current_daily_loss_pct=daily_loss_pct,
                )
                if risk.approved:
                    # Drop the portfolio read snapshot, then recheck the persistent
                    # operator state immediately before obtaining the write permit.
                    await session.rollback()
                    if not await acquire_entry_permit(session):
                        result["execution"] = {"status": "blocked_by_operator_control",
                            "reason": "Pause or kill switch changed while the AI proposal was in flight."}
                        session.add(AgentRun(agent="risk_guardian", status="blocked",
                            summary="Futures paper entry cancelled by operator control before commit."))
                    else:
                        position = await open_futures_paper_position(session, proposal.model_dump(), risk)
                        result["execution"] = {"status": "futures_paper_position_opened", "position_id": position.id,
                        "symbol": position.symbol, "side": position.side, "leverage": position.leverage,
                        "entry_price": position.entry_price, "estimated_liquidation_price": position.estimated_liquidation_price,
                        "liquidation_model": "constant maintenance-margin-rate approximation"}
                        session.add(AgentRun(agent="risk_guardian", status="approved",
                            summary=f"Approved isolated Futures paper {direction} {proposal.symbol} at {proposal.leverage}x."))
                        session.add(AgentRun(agent="futures_paper_executor", status="simulated",
                            summary=f"Opened isolated Futures paper {direction} {proposal.symbol}; no exchange order."))
                else:
                    result["execution"] = {"status": "rejected", "reasons": risk.reasons}
                    session.add(AgentRun(agent="risk_guardian", status="rejected",
                        summary="Futures proposal rejected: " + "; ".join(risk.reasons)[:1800]))
            else:
                decision = validate_proposal(proposal, available_balance, open_count,
                    current_daily_loss_pct=daily_loss_pct, current_exposure_pct=exposure_pct,
                    portfolio_equity=equity)
                if decision.approved:
                    await session.rollback()
                    if not await acquire_entry_permit(session):
                        result["execution"] = {"status": "blocked_by_operator_control",
                            "reason": "Pause or kill switch changed while the AI proposal was in flight."}
                        session.add(AgentRun(agent="risk_guardian", status="blocked",
                            summary="Spot paper entry cancelled by operator control before commit."))
                    else:
                        order = await execute_paper(session, proposal, decision)
                        result["execution"] = {"status": "spot_paper_order_created", "order_id": order.id,
                            "symbol": order.symbol, "entry_price": order.entry_price}
                        session.add(AgentRun(agent="risk_guardian", status="approved",
                            summary=f"Approved Spot paper proposal {proposal.symbol}."))
                        session.add(AgentRun(agent="paper_executor", status="simulated",
                            summary=f"Created simulated Spot buy for {proposal.symbol}."))
                else:
                    result["execution"] = {"status": "rejected", "reasons": decision.reasons}
                    session.add(AgentRun(agent="risk_guardian", status="rejected",
                        summary="Spot proposal rejected: " + "; ".join(decision.reasons)[:1800]))
        except Exception as exc:
            result["execution"] = {"status": "rejected_before_execution", "reason": str(exc)[:300]}
            session.add(AgentRun(agent="risk_guardian", status="error",
                summary=f"Proposal validation failed: {type(exc).__name__}"))
    else:
        result["execution"] = {"status": "no_trade", "reason": "No valid proposal; no-trade is a valid decision."}

    await session.commit()
    result["candidate_count"] = len(candidates)
    result["futures_candidate_count"] = len(futures_candidates)
    result["futures_data_error"] = futures_error
    result["live_signal_count"] = len(live_signals)
    result["warmed_historical_candles"] = warmed_candles
    result["paper_portfolio"] = {
        "equity": round(equity, 2), "available_balance": round(available_balance, 2),
        "open_positions": open_count, "spot_open_notional": round(spot_notional, 2),
        "futures_open_notional": round(futures_notional, 2), "futures_margin_used": round(futures_margin, 2),
        "exposure_pct": round(exposure_pct, 3), "daily_loss_pct": round(daily_loss_pct, 4),
    }
    result["mode"] = "autonomous_paper"
    result["control"] = control_state
    return result
