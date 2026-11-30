import asyncio

import pytest
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

from app.config import settings
from app.db import Base, PaperOrder
from app.market import BinancePublicMarket
from app.paper import execute_paper, monitor_open_paper_orders
from app.schemas import TradeProposal, RiskDecision


def test_spot_paper_reserves_entry_fee_and_adds_exit_fee(monkeypatch):
    async def run():
        monkeypatch.setattr(settings, "paper_slippage_bps", 0.0)
        monkeypatch.setattr(settings, "paper_fee_rate", 0.001)

        async def fake_last_prices(self):
            return {"BTCUSDT": 102.0}

        monkeypatch.setattr(BinancePublicMarket, "last_prices", fake_last_prices)
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with sessions() as session:
                proposal = TradeProposal(
                    symbol="BTCUSDT", side="buy", market="spot", entry_price=100.0,
                    stop_loss=99.0, take_profit=102.0, quantity=1.0,
                    thesis="Spot paper test with deterministic fee accounting",
                    confidence=0.9, horizon_minutes=5,
                )
                decision = RiskDecision(approved=True, reasons=[], max_notional=100.0)
                order = await execute_paper(session, proposal, decision)
                assert order.status == "open"
                assert order.fees_paid == pytest.approx(0.1)

                closed = await monitor_open_paper_orders(session, {"BTCUSDT":{"best_bid":101.9,"book_age_seconds":0}})
                assert len(closed) == 1
                assert closed[0]["exit_reference"] == "best_bid"
                await session.refresh(order)
                assert order.status == "closed"
                assert order.exit_price == pytest.approx(101.9)
                assert order.fees_paid == pytest.approx(0.2019)
                assert order.realized_pnl == pytest.approx(1.6981)
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_spot_executor_cannot_be_called_directly_while_paused():
    from app.control import pause_system
    from sqlalchemy import select

    async def run():
        engine=create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        sessions=async_sessionmaker(engine,expire_on_commit=False)
        try:
            async with sessions() as session:
                await pause_system(session,"direct executor safety test")
                proposal=TradeProposal(
                    symbol="BTCUSDT",side="buy",market="spot",entry_price=100.0,
                    stop_loss=99.0,take_profit=102.0,quantity=1.0,
                    thesis="direct executor control test",confidence=0.9,horizon_minutes=5,
                )
                decision=RiskDecision(approved=True,reasons=[],max_notional=100.0)
                with pytest.raises(RuntimeError,match="operator pause/kill switch"):
                    await execute_paper(session,proposal,decision)
                rows=(await session.execute(select(PaperOrder))).scalars().all()
                assert rows==[]
        finally:
            await engine.dispose()
    asyncio.run(run())
