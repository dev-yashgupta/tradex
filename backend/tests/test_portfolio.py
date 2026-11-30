import asyncio
from datetime import datetime, timezone

import pytest
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

from app.config import settings
from app.db import Base, PaperOrder, FuturesPaperPosition
from app.portfolio import get_paper_portfolio_snapshot


class FakeAnalytics:
    def __init__(self, spot_features=None, futures_events=None):
        self.spot_features = spot_features or []
        self.futures_events = futures_events or []
    def snapshot(self, market=None, include_inactive=False):
        return self.spot_features if market == "spot" else []
    def market_event_snapshot(self):
        return self.futures_events


def test_shared_portfolio_includes_marked_spot_and_futures_unrealized_pnl():
    async def run():
        engine=create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        sessions=async_sessionmaker(engine,expire_on_commit=False)
        try:
            async with sessions() as session:
                now=datetime.now(timezone.utc)
                session.add(PaperOrder(
                    symbol="BTCUSDT",side="buy",market="spot",quantity=2.0,
                    entry_price=100.0,stop_loss=90.0,take_profit=120.0,
                    status="open",fees_paid=0.2,created_at=now,
                ))
                session.add(FuturesPaperPosition(
                    symbol="ETHUSDT",side="long",quantity=1.0,leverage=2,
                    entry_price=100.0,mark_price=100.0,stop_loss=90.0,take_profit=120.0,
                    initial_margin=50.0,maintenance_margin_rate=0.005,
                    estimated_liquidation_price=50.25,unrealized_pnl=0.0,
                    fees_paid=0.05,funding_paid=0.5,funding_rate=0.0001,
                    status="open",created_at=now,
                ))
                await session.commit()
                analytics=FakeAnalytics(
                    spot_features=[{"symbol":"BTCUSDT","features":{
                        "best_bid":90.0,"book_age_seconds":0.2,"last_price":90.1}}],
                    futures_events=[{"market":"futures_market","kind":"mark_price","symbol":"ETHUSDT",
                        "received_at":now.isoformat(),"payload":{"mark_price":90.0}}],
                )
                result=await get_paper_portfolio_snapshot(session,analytics)
                assert result["marking_complete"] is True
                assert result["spot_unrealized_pnl"] == pytest.approx(-20.0)
                assert result["futures_unrealized_pnl"] == pytest.approx(-9.5)
                assert result["unrealized_pnl"] == pytest.approx(-29.5)
                assert result["spot_open_exposure"] == pytest.approx(180.0)
                assert result["futures_open_notional"] == pytest.approx(90.0)
                assert result["equity"] == pytest.approx(9970.25)
                assert result["available_balance"] == pytest.approx(9740.25)
                assert result["daily_pnl_proxy"] == pytest.approx(-29.75)
                assert result["daily_loss_pct"] == pytest.approx(round(29.75/9970.25*100, 4))
        finally:
            await engine.dispose()
    asyncio.run(run())


def test_incomplete_open_spot_mark_blocks_new_paper_entries(monkeypatch):
    async def fail_book(self, symbol):
        raise RuntimeError("BBO unavailable")
    async def fail_tickers(self):
        raise RuntimeError("ticker unavailable")
    monkeypatch.setattr("app.portfolio.BinancePublicMarket.get_book_ticker",fail_book)
    monkeypatch.setattr("app.portfolio.BinancePublicMarket.last_prices",fail_tickers)

    async def run():
        engine=create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        sessions=async_sessionmaker(engine,expire_on_commit=False)
        try:
            async with sessions() as session:
                session.add(PaperOrder(
                    symbol="BTCUSDT",side="buy",market="spot",quantity=1,
                    entry_price=100,stop_loss=90,take_profit=120,status="open",fees_paid=0.1,
                ))
                await session.commit()
                result=await get_paper_portfolio_snapshot(session,FakeAnalytics())
                assert result["marking_complete"] is False
                assert result["available_balance"] == 0
                assert result["daily_loss_pct"] >= settings.max_daily_loss_pct
                assert result["marking_warnings"]
        finally:
            await engine.dispose()
    asyncio.run(run())
