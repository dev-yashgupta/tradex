import asyncio
from datetime import datetime, timezone

import pytest
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

from app.config import settings
from app.db import Base, FuturesPaperPosition
from app.futures_execution import monitor_futures_paper_positions


def test_futures_long_exit_uses_best_bid_but_mark_price_triggers_stop(monkeypatch):
    async def run():
        monkeypatch.setattr(settings, "paper_slippage_bps", 0.0)
        monkeypatch.setattr(settings, "paper_futures_fee_rate", 0.0)
        monkeypatch.setattr(settings, "paper_futures_liquidation_fee_rate", 0.0)
        stamp = datetime.now(timezone.utc).isoformat()
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with sessions() as session:
                position = FuturesPaperPosition(
                    symbol="BTCUSDT", side="long", quantity=1.0, leverage=2,
                    entry_price=100.0, mark_price=100.0, stop_loss=99.0, take_profit=105.0,
                    initial_margin=50.0, maintenance_margin_rate=0.005,
                    estimated_liquidation_price=50.251256, unrealized_pnl=0.0,
                    fees_paid=0.0, funding_paid=0.0, funding_rate=0.0, status="open",
                )
                session.add(position)
                await session.commit()
                await session.refresh(position)

                events = [
                    {"market":"futures_market","symbol":"BTCUSDT","kind":"mark_price",
                     "received_at":stamp,"payload":{"mark_price":98.0,"funding_rate":0.0,
                        "next_funding_time":None}},
                    {"market":"futures_public","symbol":"BTCUSDT","kind":"book_ticker",
                     "received_at":stamp,"payload":{"bid":97.8,"ask":98.1}},
                ]
                closed = await monitor_futures_paper_positions(session, events)
                assert len(closed) == 1
                assert closed[0]["reason"] == "stop_loss"
                assert closed[0]["exit_reference"] == "best_bid_ask"
                await session.refresh(position)
                assert position.exit_price == pytest.approx(97.8)
                assert position.realized_pnl == pytest.approx(-2.2)
                assert position.status == "closed"
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_futures_long_exit_falls_back_to_mark_when_book_is_stale(monkeypatch):
    async def fail_book(self, symbol):
        raise RuntimeError("book endpoint offline")
    monkeypatch.setattr("app.futures_execution.BinancePublicFuturesMarket.get_book_ticker", fail_book)

    async def run():
        monkeypatch.setattr(settings, "paper_slippage_bps", 0.0)
        monkeypatch.setattr(settings, "paper_futures_fee_rate", 0.0)
        monkeypatch.setattr(settings, "paper_futures_liquidation_fee_rate", 0.0)
        from datetime import timedelta
        now = datetime.now(timezone.utc)
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with sessions() as session:
                position = FuturesPaperPosition(
                    symbol="BTCUSDT", side="long", quantity=1.0, leverage=2,
                    entry_price=100.0, mark_price=100.0, stop_loss=99.0, take_profit=105.0,
                    initial_margin=50.0, maintenance_margin_rate=0.005,
                    estimated_liquidation_price=50.251256, unrealized_pnl=0.0,
                    fees_paid=0.0, funding_paid=0.0, funding_rate=0.0, status="open",
                )
                session.add(position)
                await session.commit()
                await session.refresh(position)
                events = [
                    {"market":"futures_market","symbol":"BTCUSDT","kind":"mark_price",
                     "received_at":now.isoformat(),"payload":{"mark_price":98.0,"funding_rate":0.0}},
                    {"market":"futures_public","symbol":"BTCUSDT","kind":"book_ticker",
                     "received_at":(now-timedelta(seconds=60)).isoformat(),"payload":{"bid":97.8,"ask":98.1}},
                ]
                closed = await monitor_futures_paper_positions(session, events)
                assert len(closed) == 1
                assert closed[0]["exit_reference"] == "mark_price_fallback"
                await session.refresh(position)
                assert position.exit_price == pytest.approx(98.0)
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_missing_websocket_mark_recovers_from_public_rest_and_closes_position(monkeypatch):
    async def rest_mark(self, symbol):
        return {"markPrice":"98.0","mark_price":98.0,"lastFundingRate":"0.0001",
                "funding_rate":0.0001,"nextFundingTime":1999999999999,
                "next_funding_time":1999999999999}

    async def rest_book(self, symbol):
        return {"bid":97.8,"ask":98.1}

    async def no_rules(*args, **kwargs):
        raise RuntimeError("exchange info unavailable")

    monkeypatch.setattr("app.futures_execution.BinancePublicFuturesMarket.get_mark_data", rest_mark)
    monkeypatch.setattr("app.futures_execution.BinancePublicFuturesMarket.get_book_ticker", rest_book)
    monkeypatch.setattr("app.futures_execution.get_symbol_rules", no_rules)

    async def run():
        monkeypatch.setattr(settings,"paper_slippage_bps",0.0)
        monkeypatch.setattr(settings,"paper_futures_fee_rate",0.0)
        monkeypatch.setattr(settings,"paper_futures_liquidation_fee_rate",0.0)
        engine=create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        sessions=async_sessionmaker(engine,expire_on_commit=False)
        try:
            async with sessions() as session:
                position=FuturesPaperPosition(
                    symbol="BTCUSDT",side="long",quantity=1.0,leverage=2,
                    entry_price=100.0,mark_price=100.0,stop_loss=99.0,take_profit=105.0,
                    initial_margin=50.0,maintenance_margin_rate=0.005,
                    estimated_liquidation_price=50.251256,unrealized_pnl=0.0,
                    fees_paid=0.0,funding_paid=0.0,funding_rate=0.0,
                    next_funding_time=None,status="open",
                )
                session.add(position)
                await session.commit()
                await session.refresh(position)
                closed=await monitor_futures_paper_positions(session,[])
                assert len(closed)==1
                assert closed[0]["reason"]=="stop_loss"
                assert closed[0]["exit_reference"]=="rest_best_bid_ask"
                await session.refresh(position)
                assert position.exit_price==pytest.approx(97.8)
                assert position.funding_rate==pytest.approx(0.0001)
                assert position.next_funding_time==1999999999999
        finally:
            await engine.dispose()
    asyncio.run(run())


def test_futures_exit_waits_until_due_funding_history_is_reconciled(monkeypatch):
    async def fail_funding(*args, **kwargs):
        raise RuntimeError("funding history temporarily unavailable")

    monkeypatch.setattr("app.futures_execution.fetch_funding_history", fail_funding)
    async def no_rules(*args, **kwargs):
        raise RuntimeError("exchange info unavailable")
    monkeypatch.setattr("app.futures_execution.get_symbol_rules", no_rules)

    async def run():
        monkeypatch.setattr(settings,"paper_slippage_bps",0.0)
        stamp=datetime.now(timezone.utc).isoformat()
        now_ms=int(datetime.now(timezone.utc).timestamp()*1000)
        engine=create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        sessions=async_sessionmaker(engine,expire_on_commit=False)
        try:
            async with sessions() as session:
                position=FuturesPaperPosition(
                    symbol="BTCUSDT",side="long",quantity=1.0,leverage=2,
                    entry_price=100.0,mark_price=100.0,stop_loss=99.0,take_profit=105.0,
                    initial_margin=50.0,maintenance_margin_rate=0.005,
                    estimated_liquidation_price=50.251256,unrealized_pnl=0.0,
                    fees_paid=0.0,funding_paid=0.0,funding_rate=0.0,
                    next_funding_time=now_ms-1000,status="open",
                )
                session.add(position)
                await session.commit()
                await session.refresh(position)
                events=[{"market":"futures_market","symbol":"BTCUSDT","kind":"mark_price",
                    "received_at":stamp,"payload":{"mark_price":98.0,"funding_rate":0.0001,
                    "next_funding_time":None}},
                    {"market":"futures_public","symbol":"BTCUSDT","kind":"book_ticker",
                    "received_at":stamp,"payload":{"bid":97.8,"ask":98.1}}]
                closed=await monitor_futures_paper_positions(session,events)
                assert closed==[]
                await session.refresh(position)
                assert position.status=="open"
                assert position.exit_price is None
        finally:
            await engine.dispose()
    asyncio.run(run())
