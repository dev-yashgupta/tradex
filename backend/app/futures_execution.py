"""Persistence and mark-price monitoring for isolated Futures paper positions.

All liquidation figures use a single configured MMR and omit Binance's tier-specific
maintenance amount, clearing fees and account-specific margin settings. This is
a research simulator only, not an exchange liquidation calculator.
"""
from datetime import datetime, timezone
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db import FuturesPaperPosition
from app.market import BinancePublicFuturesMarket
from app.control import acquire_entry_permit, EntryPermitDenied
from app.backtesting import fetch_funding_history
from app.execution import adverse_fill_price
from app.exchange_rules import get_symbol_rules, round_price
from decimal import Decimal
from app.futures_paper import (
    FuturesRisk, estimate_isolated_liquidation_price, unrealized_pnl,
    funding_payment, liquidation_triggered, validate_futures_paper_proposal,
)


def validate_and_size_futures(
    *, side: str, entry_price: float, stop_loss: float, take_profit: float,
    quantity: float, leverage: int, available_balance: float,
    open_positions: int, current_exposure: float, equity: float, confidence: float,
    current_daily_loss_pct: float = 0.0,
) -> FuturesRisk:
    return validate_futures_paper_proposal(
        side=side, entry_price=entry_price, stop_loss=stop_loss, take_profit=take_profit,
        quantity=quantity, leverage=leverage, available_balance=available_balance,
        open_positions=open_positions, current_exposure=current_exposure, equity=equity,
        confidence=confidence, fee_rate=settings.paper_futures_fee_rate,
        max_risk_pct=settings.max_position_risk_pct,
        max_exposure_pct=settings.max_portfolio_exposure_pct,
        max_positions=settings.max_open_positions, min_rr=settings.min_risk_reward,
        min_confidence=settings.min_agent_confidence,
        maintenance_margin_rate=settings.paper_futures_maintenance_margin_rate,
        max_leverage=settings.paper_futures_max_leverage,
        current_daily_loss_pct=current_daily_loss_pct,
        max_daily_loss_pct=settings.max_daily_loss_pct,
    )


async def open_futures_paper_position(session: AsyncSession, proposal: dict, risk: FuturesRisk) -> FuturesPaperPosition:
    if not risk.approved:
        raise ValueError("Futures paper risk rejected: " + "; ".join(risk.reasons))
    if not await acquire_entry_permit(session):
        raise EntryPermitDenied("Futures paper entry blocked by operator pause/kill switch.")
    side = "long" if proposal["side"] == "buy" else "short"
    # Proposal entry is already the independently validated adverse simulated fill.
    entry = float(proposal["entry_price"])
    notional = entry * float(proposal["quantity"])
    margin = notional / int(proposal["leverage"])
    opening_fee = notional * settings.paper_futures_fee_rate
    # Recalculate liquidation from simulated fill. Constant MMR is explicitly an approximation.
    liq = estimate_isolated_liquidation_price(
        side, entry, float(proposal["quantity"]), margin,
        settings.paper_futures_maintenance_margin_rate,
    )
    position = FuturesPaperPosition(
        symbol=proposal["symbol"], side=side, quantity=float(proposal["quantity"]),
        leverage=int(proposal["leverage"]), entry_price=entry, mark_price=entry,
        stop_loss=float(proposal["stop_loss"]), take_profit=float(proposal["take_profit"]),
        initial_margin=margin, maintenance_margin_rate=settings.paper_futures_maintenance_margin_rate,
        estimated_liquidation_price=liq, unrealized_pnl=0.0, fees_paid=opening_fee,
        funding_paid=0.0, funding_rate=float(proposal.get("funding_rate") or 0),
        next_funding_time=proposal.get("next_funding_time"), status="open",
    )
    session.add(position)
    await session.commit()
    await session.refresh(position)
    return position


async def monitor_futures_paper_positions(
    session: AsyncSession, latest_events: list[dict],
) -> list[dict]:
    positions = (await session.execute(
        select(FuturesPaperPosition).where(FuturesPaperPosition.status == "open")
    )).scalars().all()
    if not positions:
        return []

    marks: dict[str, dict] = {}
    books: dict[str, dict] = {}
    for event in latest_events:
        if event.get("market") == "futures_market" and event.get("kind") == "mark_price":
            marks[event.get("symbol", "")] = event
        elif event.get("market") == "futures_public" and event.get("kind") == "book_ticker":
            books[event.get("symbol", "")] = event

    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    slip = settings.paper_slippage_bps / 10_000
    updates = []
    for position in positions:
        mark_wrapper = marks.get(position.symbol)
        mark_event = (mark_wrapper or {}).get("payload", {})
        try:
            received_at = datetime.fromisoformat(str((mark_wrapper or {}).get("received_at")))
            age_seconds = (datetime.now(timezone.utc) - received_at).total_seconds()
        except (TypeError, ValueError):
            age_seconds = float("inf")
        if not mark_wrapper or age_seconds < -2 or age_seconds > settings.market_stale_after_seconds:
            # Reconnect/restart fallback: fetch current public mark and funding metadata.
            try:
                mark_event = await BinancePublicFuturesMarket().get_mark_data(position.symbol)
                mark_wrapper = {
                    "market": "futures_market", "kind": "mark_price", "symbol": position.symbol,
                    "received_at": datetime.now(timezone.utc).isoformat(), "payload": mark_event,
                }
                marks[position.symbol] = mark_wrapper
            except Exception:
                continue  # Fail closed; never close a Futures position on stale marks.
        mark = float(mark_event.get("markPrice", mark_event.get("mark_price", 0)) or 0)
        if mark <= 0:
            continue
        position.mark_price = mark
        reported_rate = float(mark_event.get("funding_rate") or 0)
        reported_next = int(mark_event.get("next_funding_time") or 0)
        scheduled_next = position.next_funding_time

        # Reconcile due settlements using Binance's public historical funding records.
        # This survives a missed WebSocket timestamp and applies every record at most once.
        if scheduled_next and now_ms >= scheduled_next and (position.last_funding_time or 0) < scheduled_next:
            start_ms = (position.last_funding_time + 1) if position.last_funding_time else scheduled_next
            try:
                funding_records = await fetch_funding_history(
                    position.symbol, start_ms, now_ms, max_records=100,
                )
            except Exception:
                # Do not close the position until due funding has been reconciled.
                continue
            applied_scheduled = False
            for record in funding_records:
                funding_time = int(record["time"])
                if funding_time < scheduled_next or funding_time > now_ms:
                    continue
                if position.last_funding_time and funding_time <= position.last_funding_time:
                    continue
                funding_mark = float(record.get("mark_price") or mark)
                rate = float(record["rate"])
                cashflow = funding_payment(position.side, funding_mark, position.quantity, rate)
                position.funding_paid += cashflow
                position.last_funding_time = funding_time
                if funding_time >= scheduled_next:
                    applied_scheduled = True
                effective_margin = max(0.0, position.initial_margin + position.funding_paid)
                position.estimated_liquidation_price = estimate_isolated_liquidation_price(
                    position.side, position.entry_price, position.quantity, max(effective_margin, 1e-9),
                    position.maintenance_margin_rate,
                )

        # Do not replace an overdue settlement timestamp until the historical ledger
        # has been reconciled; otherwise a newer nextFundingTime could hide a missed payment.
        if reported_next and (not scheduled_next or reported_next > scheduled_next):
            if not scheduled_next or (position.last_funding_time or 0) >= scheduled_next:
                position.next_funding_time = reported_next
        position.funding_rate = reported_rate

        upnl = unrealized_pnl(position.side, position.entry_price, mark, position.quantity)
        position.unrealized_pnl = upnl
        exit_reason = None
        if liquidation_triggered(position.side, mark, position.estimated_liquidation_price):
            exit_reason = "estimated_liquidation"
        elif position.side == "long" and mark <= position.stop_loss:
            exit_reason = "stop_loss"
        elif position.side == "long" and mark >= position.take_profit:
            exit_reason = "take_profit"
        elif position.side == "short" and mark >= position.stop_loss:
            exit_reason = "stop_loss"
        elif position.side == "short" and mark <= position.take_profit:
            exit_reason = "take_profit"

        if not exit_reason:
            continue

        exit_side = "sell" if position.side == "long" else "buy"
        # Mark price triggers stops/liquidation; executable BBO prices the simulated close.
        # Long closes sell at bid; short closes buy at ask. Fall back to mark only if
        # the book ticker is missing/stale so the paper monitor can still close a position.
        book_wrapper = books.get(position.symbol, {})
        book_payload = book_wrapper.get("payload", {})
        try:
            book_received = datetime.fromisoformat(str(book_wrapper.get("received_at")))
            book_age = (datetime.now(timezone.utc) - book_received).total_seconds()
        except (TypeError, ValueError):
            book_age = float("inf")
        book_price = float(book_payload.get("bid" if position.side == "long" else "ask") or 0)
        use_book = book_price > 0 and -2 <= book_age <= settings.max_scalp_signal_age_seconds
        exit_reference = book_price if use_book else mark
        reference_name = "best_bid_ask" if use_book else "mark_price_fallback"
        if not use_book:
            try:
                rest_book = await BinancePublicFuturesMarket().get_book_ticker(position.symbol)
                exit_reference = float(rest_book["bid" if position.side == "long" else "ask"])
                reference_name = "rest_best_bid_ask"
            except Exception:
                # Mark remains the last-resort reference so risk-triggered exits are not
                # permanently blocked by a book ticker endpoint outage.
                pass
        exit_fill = adverse_fill_price(exit_reference, exit_side, settings.paper_slippage_bps)
        try:
            rules = await get_symbol_rules("futures", position.symbol)
            exit_fill = float(round_price(Decimal(str(exit_fill)), rules, exit_side))
        except Exception:
            # Keep position monitoring operational during a metadata endpoint outage.
            pass
        raw_pnl = unrealized_pnl(position.side, position.entry_price, exit_fill, position.quantity)
        closing_fee = exit_fill * position.quantity * settings.paper_futures_fee_rate
        total_fees = position.fees_paid + closing_fee
        liquidation_fee = exit_fill * position.quantity * settings.paper_futures_liquidation_fee_rate if exit_reason == "estimated_liquidation" else 0.0
        realized = raw_pnl + position.funding_paid - total_fees - liquidation_fee
        if exit_reason == "estimated_liquidation":
            realized = max(realized, -position.initial_margin)
        position.exit_price = exit_fill
        position.fees_paid = total_fees
        position.realized_pnl = realized
        position.unrealized_pnl = 0.0
        position.status = "liquidated_estimate" if exit_reason == "estimated_liquidation" else "closed"
        position.exit_reason = exit_reason
        position.closed_at = datetime.now(timezone.utc)
        updates.append({"id": position.id, "symbol": position.symbol, "side": position.side,
            "reason": exit_reason, "exit_reference": reference_name,
            "exit_price": exit_fill, "realized_pnl": realized,
            "funding_cashflow": position.funding_paid, "fees_paid": total_fees})
    if positions:
        await session.commit()
    return updates


async def futures_paper_portfolio(session: AsyncSession) -> dict:
    positions = (await session.execute(select(FuturesPaperPosition))).scalars().all()
    closed = [p for p in positions if p.status != "open"]
    opened = [p for p in positions if p.status == "open"]
    realized = sum(float(p.realized_pnl or 0) for p in closed)
    unrealized = sum(float(p.unrealized_pnl or 0) + float(p.funding_paid or 0) for p in opened)
    margin_used = sum(float(p.initial_margin) for p in opened)
    open_fees_paid = sum(float(p.fees_paid or 0) for p in opened)
    notional = sum(float(p.entry_price * p.quantity) for p in opened)
    return {"positions": len(positions), "open_positions": len(opened), "closed_positions": len(closed),
        "realized_pnl": round(realized, 4), "unrealized_pnl": round(unrealized, 4),
        "margin_used": round(margin_used, 4), "open_notional": round(notional, 4),
        "fees_paid": round(sum(float(p.fees_paid or 0) for p in positions), 4),
        "open_fees_paid": round(open_fees_paid, 4),
        "funding_cashflow": round(sum(float(p.funding_paid or 0) for p in positions), 4),
        "mode": "isolated_futures_paper_approximation"}
