"""Shared Spot/Futures paper-account valuation used by risk checks and dashboard."""
from __future__ import annotations

from datetime import datetime, timezone
import json
from types import SimpleNamespace
from sqlalchemy import select, desc
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db import PaperOrder, FuturesPaperPosition, PortfolioSnapshot
from app.market import BinancePublicMarket, BinancePublicFuturesMarket
from app.futures_paper import unrealized_pnl


def _event_age(event: dict) -> float:
    try:
        stamp = datetime.fromisoformat(str(event.get("received_at")))
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - stamp).total_seconds()
    except (TypeError, ValueError):
        return float("inf")


async def get_paper_portfolio_snapshot(session: AsyncSession, analytics=None) -> dict:
    loaded_spot = (await session.execute(select(PaperOrder))).scalars().all()
    loaded_futures = (await session.execute(select(FuturesPaperPosition))).scalars().all()
    # Copy the ledger snapshot into plain values, then release the read transaction
    # before any REST fallback requests. Operator controls remain responsive.
    spot_rows = [SimpleNamespace(
        id=row.id, symbol=row.symbol, side=row.side, status=row.status,
        quantity=float(row.quantity), entry_price=float(row.entry_price),
        realized_pnl=row.realized_pnl, fees_paid=row.fees_paid,
        created_at=row.created_at, closed_at=row.closed_at,
    ) for row in loaded_spot]
    futures_rows = [SimpleNamespace(
        id=row.id, symbol=row.symbol, side=row.side, status=row.status,
        quantity=float(row.quantity), entry_price=float(row.entry_price),
        realized_pnl=row.realized_pnl, fees_paid=row.fees_paid,
        funding_paid=row.funding_paid, initial_margin=float(row.initial_margin),
        created_at=row.created_at, closed_at=row.closed_at,
    ) for row in loaded_futures]
    await session.rollback()

    spot_open = [row for row in spot_rows if row.status == "open"]
    spot_closed = [row for row in spot_rows if row.status == "closed"]
    futures_open = [row for row in futures_rows if row.status == "open"]
    futures_closed = [row for row in futures_rows if row.status != "open"]

    spot_realized = sum(float(row.realized_pnl or 0) for row in spot_closed)
    futures_realized = sum(float(row.realized_pnl or 0) for row in futures_closed)
    spot_open_fees = sum(float(row.fees_paid or 0) for row in spot_open)
    futures_open_fees = sum(float(row.fees_paid or 0) for row in futures_open)

    spot_features: dict[str, dict] = {}
    futures_marks: dict[str, tuple[float, str]] = {}
    if analytics is not None:
        try:
            for item in analytics.snapshot(market="spot", include_inactive=True):
                spot_features[item["symbol"]] = item.get("features") or {}
        except Exception:
            pass
        try:
            for event in analytics.market_event_snapshot():
                if event.get("market") == "futures_market" and event.get("kind") == "mark_price":
                    age = _event_age(event)
                    mark = float((event.get("payload") or {}).get("mark_price") or 0)
                    if mark > 0 and -2 <= age <= settings.market_stale_after_seconds:
                        futures_marks[event.get("symbol", "")] = (mark, "websocket_mark")
        except Exception:
            pass

    spot_prices: dict[str, tuple[float, str]] = {}
    missing_spot: list[str] = []
    for row in spot_open:
        features = spot_features.get(row.symbol, {})
        bid = float(features.get("best_bid") or 0)
        book_age = features.get("book_age_seconds")
        if bid > 0 and book_age is not None and 0 <= float(book_age) <= settings.max_scalp_signal_age_seconds:
            spot_prices[row.symbol] = (bid, "websocket_best_bid")
        else:
            missing_spot.append(row.symbol)

    # A fresh REST BBO is the valuation fallback after a restart or a stale WebSocket.
    for symbol in dict.fromkeys(missing_spot):
        try:
            quote = await BinancePublicMarket().get_book_ticker(symbol)
            spot_prices[symbol] = (float(quote["bid"]), "rest_best_bid")
        except Exception:
            continue

    # If BBO is unavailable, a current ticker is a last-resort mark, but is explicitly
    # labelled as a proxy rather than pretending it is an executable bid.
    remaining_spot = [row.symbol for row in spot_open if row.symbol not in spot_prices]
    if remaining_spot:
        try:
            tickers = await BinancePublicMarket().last_prices()
            for symbol in dict.fromkeys(remaining_spot):
                value = float(tickers.get(symbol) or 0)
                if value > 0:
                    spot_prices[symbol] = (value, "rest_last_price_proxy")
        except Exception:
            pass

    spot_mark_complete = all(row.symbol in spot_prices for row in spot_open)
    spot_unrealized = sum(
        (spot_prices[row.symbol][0] - row.entry_price) * row.quantity
        for row in spot_open if row.symbol in spot_prices
    )
    spot_market_value = sum(
        spot_prices[row.symbol][0] * row.quantity
        for row in spot_open if row.symbol in spot_prices
    )
    spot_entry_notional = sum(row.entry_price * row.quantity for row in spot_open)

    futures_market_values: dict[str, float] = {}
    missing_futures: list[FuturesPaperPosition] = []
    for row in futures_open:
        mark = futures_marks.get(row.symbol)
        if mark:
            futures_market_values[row.symbol] = mark[0]
        else:
            missing_futures.append(row)

    for row in missing_futures:
        try:
            data = await BinancePublicFuturesMarket().get_mark_data(row.symbol)
            mark = float(data.get("mark_price") or data.get("markPrice") or 0)
            if mark > 0:
                futures_market_values[row.symbol] = mark
        except Exception:
            continue

    futures_mark_complete = all(row.symbol in futures_market_values for row in futures_open)
    futures_unrealized = sum(
        unrealized_pnl(row.side, row.entry_price, futures_market_values[row.symbol], row.quantity)
        + float(row.funding_paid or 0)
        for row in futures_open if row.symbol in futures_market_values
    )
    futures_market_notional = sum(
        futures_market_values[row.symbol] * row.quantity
        for row in futures_open if row.symbol in futures_market_values
    )
    futures_entry_notional = sum(row.entry_price * row.quantity for row in futures_open)
    futures_margin = sum(float(row.initial_margin) for row in futures_open)

    marking_complete = spot_mark_complete and futures_mark_complete
    warnings = []
    if not spot_mark_complete:
        warnings.append("One or more open Spot positions could not be marked from a fresh bid or ticker.")
    if not futures_mark_complete:
        warnings.append("One or more open Futures positions could not be marked from a fresh mark price.")

    realized_total = spot_realized + futures_realized
    unrealized_total = spot_unrealized + futures_unrealized
    equity = max(
        0.0,
        settings.paper_starting_balance + realized_total + unrealized_total
        - spot_open_fees - futures_open_fees,
    )
    available_balance = max(0.0, equity - spot_market_value - futures_margin) if marking_complete else 0.0
    exposure_notional = spot_market_value + futures_market_notional
    exposure_pct = exposure_notional / equity * 100 if equity else 100.0

    today = datetime.now(timezone.utc).date()
    daily_spot_realized = sum(
        float(row.realized_pnl or 0) for row in spot_closed
        if row.closed_at and row.closed_at.date() == today
    )
    daily_futures_realized = sum(
        float(row.realized_pnl or 0) for row in futures_closed
        if row.closed_at and row.closed_at.date() == today
    )
    spot_fees_today = sum(
        float(row.fees_paid or 0) for row in spot_open
        if row.created_at and row.created_at.date() == today
    )
    futures_fees_today = sum(
        float(row.fees_paid or 0) for row in futures_open
        if row.created_at and row.created_at.date() == today
    )
    daily_pnl_proxy = (
        daily_spot_realized + daily_futures_realized + unrealized_total
        - spot_fees_today - futures_fees_today
    )
    daily_loss_pct = max(0.0, -daily_pnl_proxy) / max(equity, 1.0) * 100
    if not marking_complete:
        # Do not permit another entry while any open position has no current mark.
        daily_loss_pct = max(daily_loss_pct, settings.max_daily_loss_pct)

    spot_mark_sources = {
        row.symbol: spot_prices[row.symbol][1]
        for row in spot_open if row.symbol in spot_prices
    }
    return {
        "starting_balance": settings.paper_starting_balance,
        "equity": round(equity, 4),
        "available_balance": round(available_balance, 4),
        "realized_pnl": round(realized_total, 4),
        "spot_realized_pnl": round(spot_realized, 4),
        "futures_realized_pnl": round(futures_realized, 4),
        "unrealized_pnl": round(unrealized_total, 4),
        "spot_unrealized_pnl": round(spot_unrealized, 4),
        "futures_unrealized_pnl": round(futures_unrealized, 4),
        "open_positions": len(spot_open) + len(futures_open),
        "spot_open_exposure": round(spot_market_value, 4),
        "spot_entry_notional": round(spot_entry_notional, 4),
        "spot_open_fees": round(spot_open_fees, 4),
        "futures_open_notional": round(futures_market_notional, 4),
        "futures_entry_notional": round(futures_entry_notional, 4),
        "futures_margin_used": round(futures_margin, 4),
        "fees_paid": round(
            sum(float(row.fees_paid or 0) for row in spot_rows)
            + sum(float(row.fees_paid or 0) for row in futures_rows), 4
        ),
        "funding_cashflow": round(
            sum(float(row.funding_paid or 0) for row in futures_rows), 4
        ),
        "exposure_pct": round(exposure_pct, 4),
        "daily_loss_pct": round(daily_loss_pct, 4),
        "daily_pnl_proxy": round(daily_pnl_proxy, 4),
        "marking_complete": marking_complete,
        "spot_mark_sources": spot_mark_sources,
        "marking_warnings": warnings,
        "mode": "paper",
    }



async def record_paper_equity_snapshot(
    session: AsyncSession, analytics=None, *, force: bool = False,
) -> dict:
    """Persist a throttled, restart-safe equity point for paper forward testing."""
    portfolio = await get_paper_portfolio_snapshot(session, analytics)
    now = datetime.now(timezone.utc)
    latest = (await session.execute(
        select(PortfolioSnapshot).order_by(desc(PortfolioSnapshot.id)).limit(1)
    )).scalars().first()
    if latest is not None and not force:
        previous_time = latest.created_at
        if previous_time.tzinfo is None:
            previous_time = previous_time.replace(tzinfo=timezone.utc)
        elapsed = (now - previous_time).total_seconds()
        interval = max(1, int(settings.portfolio_snapshot_interval_seconds))
        if elapsed < interval:
            latest_id = latest.id
            await session.rollback()
            return {
                "recorded": False, "snapshot_id": latest_id,
                "next_snapshot_in_seconds": round(interval - elapsed, 1),
                "portfolio": portfolio,
            }

    row = PortfolioSnapshot(
        equity=float(portfolio["equity"]),
        available_balance=float(portfolio["available_balance"]),
        realized_pnl=float(portfolio["realized_pnl"]),
        unrealized_pnl=float(portfolio["unrealized_pnl"]),
        exposure_pct=float(portfolio["exposure_pct"]),
        daily_loss_pct=float(portfolio["daily_loss_pct"]),
        open_positions=int(portfolio["open_positions"]),
        marking_complete=bool(portfolio["marking_complete"]),
        warnings_json=json.dumps(portfolio.get("marking_warnings", [])),
        created_at=now,
    )
    session.add(row)
    await session.commit()
    await session.refresh(row)
    return {
        "recorded": True, "snapshot_id": row.id,
        "created_at": row.created_at.isoformat(), "portfolio": portfolio,
    }
