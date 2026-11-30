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
from app.execution import adverse_fill_price, simulate_depth_fill
from app.exchange_rules import get_symbol_rules, normalize_paper_order
from app.futures_execution import validate_and_size_futures, open_futures_paper_position
from app.control import get_system_control, control_snapshot, EntryPermitDenied
from app.portfolio import get_paper_portfolio_snapshot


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

    portfolio = await get_paper_portfolio_snapshot(session, analytics)
    equity = float(portfolio["equity"])
    available_balance = float(portfolio["available_balance"])
    open_count = int(portfolio["open_positions"])
    spot_notional = float(portfolio["spot_open_exposure"])
    futures_notional = float(portfolio["futures_open_notional"])
    futures_margin = float(portfolio["futures_margin_used"])
    exposure_pct = float(portfolio["exposure_pct"])
    daily_loss_pct = float(portfolio["daily_loss_pct"])


    raw = result.get("tool_proposal")
    if raw:
        try:
            # Recheck persistent operator control immediately after the AI returns.
            # The executor still acquires the conditional write permit at commit time,
            # closing the race if Pause/Kill is pressed during later quote validation.
            latest_control = await get_system_control(session)
            latest_control_state = control_snapshot(latest_control)
            await session.rollback()
            if not latest_control_state["new_entries_allowed"]:
                raise EntryPermitDenied("Operator pause/kill switch changed during AI review.")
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
            depth_bids = signal_features.get("depth_bids") or []
            depth_asks = signal_features.get("depth_asks") or []
            if not depth_bids or not depth_asks:
                raise ValueError("Both sides of the live order-book depth snapshot are required.")
            depth_best_bid = max(float(level[0]) for level in depth_bids if len(level) >= 2)
            depth_best_ask = min(float(level[0]) for level in depth_asks if len(level) >= 2)
            if depth_best_bid <= 0 or depth_best_ask <= 0 or depth_best_ask < depth_best_bid:
                raise ValueError("Depth snapshot is invalid or crossed; refusing paper entry.")
            for depth_price, quote_price in (
                (depth_best_bid, float(signal_features.get("best_bid") or 0)),
                (depth_best_ask, float(signal_features.get("best_ask") or 0)),
            ):
                if quote_price <= 0 or abs(depth_price - quote_price) / quote_price * 100 > settings.max_proposal_price_deviation_pct:
                    raise ValueError("Depth snapshot and live BBO disagree; refusing stale-book simulation.")
            depth_levels = depth_asks if proposal.side == "buy" else depth_bids
            depth_age = signal_features.get("depth_age_seconds")
            if depth_age is None:
                raise ValueError("Fresh order-book depth is unavailable; refusing a synthetic BBO-only entry.")
            depth_fill = simulate_depth_fill(
                depth_levels, proposal.quantity, proposal.side,
                max_impact_bps=settings.paper_max_depth_impact_bps,
                depth_age_seconds=float(depth_age),
                latency_ms=settings.paper_execution_latency_ms,
                max_depth_age_seconds=settings.paper_max_depth_age_seconds,
                extra_slippage_bps=settings.paper_slippage_bps,
            )
            if depth_fill["status"] != "filled":
                raise ValueError(
                    "Depth-aware paper fill rejected: "
                    + str(depth_fill.get("reason") or depth_fill["status"])
                    + " (filled " + format(depth_fill.get("filled_quantity", 0), ".8g")
                    + " of " + format(proposal.quantity, ".8g") + ")."
                )
            depth_bbo_deviation = (
                abs(float(depth_fill["top_of_book_price"]) - execution_quote) / execution_quote * 100
            )
            if depth_bbo_deviation > settings.max_proposal_price_deviation_pct:
                raise ValueError("Depth snapshot and executable BBO disagree; refusing a crossed/stale-book simulation.")
            simulated_fill = float(depth_fill["fill_price"])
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
                "execution_model": "depth_walk_full_fill",
                "depth_bbo_deviation_pct": round(depth_bbo_deviation, 6),
                "depth_fill": depth_fill,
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
                    # Drop the portfolio read snapshot; the executor acquires the
                    # conditional DB permit and holds it through the entry commit.
                    await session.rollback()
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
        except EntryPermitDenied as exc:
            await session.rollback()
            latest_control = await get_system_control(session)
            control_state = control_snapshot(latest_control)
            result["control"] = control_state
            result["execution"] = {"status": "blocked_by_operator_control", "reason": str(exc)[:300]}
            session.add(AgentRun(agent="risk_guardian", status="blocked",
                summary="Paper entry cancelled by persistent operator control."))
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
    result["paper_portfolio"] = portfolio
    result["mode"] = "autonomous_paper"
    result["control"] = control_state
    return result
