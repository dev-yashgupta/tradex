from datetime import datetime, timezone
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.config import settings
from app.db import PaperOrder
from app.market import BinancePublicMarket
from app.schemas import TradeProposal, RiskDecision
from app.execution import adverse_fill_price
from app.exchange_rules import get_symbol_rules, round_price
from app.control import acquire_entry_permit, EntryPermitDenied
from decimal import Decimal

async def execute_paper(session: AsyncSession, proposal: TradeProposal, decision: RiskDecision) -> PaperOrder:
    if not decision.approved:
        raise ValueError("Risk guardian rejected proposal: " + "; ".join(decision.reasons))
    if proposal.market != "spot" or proposal.side != "buy":
        raise ValueError("This simulator currently supports Spot buy/long entries only.")
    if not await acquire_entry_permit(session):
        raise EntryPermitDenied("Paper entry blocked by operator pause/kill switch.")
    # Proposal entry is already the independently validated adverse simulated fill.
    simulated_entry = proposal.entry_price
    entry_fee = simulated_entry * proposal.quantity * settings.paper_fee_rate
    order = PaperOrder(symbol=proposal.symbol,side=proposal.side,market="spot",quantity=proposal.quantity,
        entry_price=simulated_entry,stop_loss=proposal.stop_loss,take_profit=proposal.take_profit,
        fees_paid=entry_fee,status="open")
    session.add(order)
    await session.commit()
    await session.refresh(order)
    return order

async def monitor_open_paper_orders(session: AsyncSession, market_quotes: dict[str, dict] | None = None) -> list[dict]:
    orders = (await session.execute(select(PaperOrder).where(PaperOrder.status=="open"))).scalars().all()
    if not orders:
        return []
    prices = await BinancePublicMarket().last_prices()
    closed = []
    slip = settings.paper_slippage_bps / 10_000
    for order in orders:
        current = prices.get(order.symbol)
        if current is None:
            continue
        exit_reason = None
        if order.side == "buy" and current <= order.stop_loss:
            exit_reason = "stop_loss"
        elif order.side == "buy" and current >= order.take_profit:
            exit_reason = "take_profit"
        if not exit_reason:
            continue
        # Trigger from the latest ticker; execute at a fresh bid when available.
        # If the stream quote is stale/missing, fall back to the public ticker.
        quote = (market_quotes or {}).get(order.symbol, {})
        bid = float(quote.get("best_bid") or 0)
        book_age = quote.get("book_age_seconds")
        use_book = bid > 0 and book_age is not None and 0 <= float(book_age) <= settings.max_scalp_signal_age_seconds
        exit_reference = bid if use_book else current
        reference_name = "best_bid" if use_book else "last_price"
        if not use_book:
            try:
                rest_book = await BinancePublicMarket().get_book_ticker(order.symbol)
                exit_reference = float(rest_book["bid"])
                reference_name = "rest_best_bid"
            except Exception:
                # Last trade remains a documented fallback when public BBO is unavailable.
                pass
        exit_fill = adverse_fill_price(exit_reference, "sell", settings.paper_slippage_bps)
        try:
            rules = await get_symbol_rules("spot", order.symbol)
            exit_fill = float(round_price(Decimal(str(exit_fill)), rules, "sell"))
        except Exception:
            # Existing paper positions must still be closable during an exchangeInfo outage.
            pass
        gross = (exit_fill - order.entry_price) * order.quantity
        closing_fee = exit_fill * order.quantity * settings.paper_fee_rate
        order.exit_price = exit_fill
        order.fees_paid = float(order.fees_paid or 0) + closing_fee
        order.realized_pnl = gross - order.fees_paid
        order.status = "closed"
        order.closed_at = datetime.now(timezone.utc)
        closed.append({"id":order.id,"symbol":order.symbol,"reason":exit_reason,
                       "exit_reference": reference_name,
                       "exit_price":exit_fill,"realized_pnl":order.realized_pnl,"fees_paid":order.fees_paid})
    if closed:
        await session.commit()
    return closed
