import asyncio
from datetime import datetime, timezone, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

from app.config import settings
from app.db import Base, PortfolioSnapshot
from app.portfolio import record_paper_equity_snapshot
from app.main import paper_portfolio_history


class EmptyAnalytics:
    def snapshot(self, market=None, include_inactive=False):
        return []
    def market_event_snapshot(self):
        return []


def test_portfolio_snapshot_is_persisted_and_throttled(monkeypatch):
    async def run():
        monkeypatch.setattr(settings,"portfolio_snapshot_interval_seconds",3600)
        engine=create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        sessions=async_sessionmaker(engine,expire_on_commit=False)
        try:
            async with sessions() as session:
                first=await record_paper_equity_snapshot(session,EmptyAnalytics())
                assert first["recorded"] is True
                assert first["snapshot_id"] is not None

                second=await record_paper_equity_snapshot(session,EmptyAnalytics())
                assert second["recorded"] is False
                assert second["snapshot_id"] == first["snapshot_id"]

                forced=await record_paper_equity_snapshot(session,EmptyAnalytics(),force=True)
                assert forced["recorded"] is True
                rows=(await session.execute(select(PortfolioSnapshot).order_by(PortfolioSnapshot.id))).scalars().all()
                assert len(rows)==2
                assert all(row.marking_complete for row in rows)
        finally:
            await engine.dispose()
    asyncio.run(run())


def test_portfolio_history_returns_chronological_points_and_complete_sample_drawdown():
    async def run():
        engine=create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        sessions=async_sessionmaker(engine,expire_on_commit=False)
        try:
            async with sessions() as session:
                now=datetime.now(timezone.utc)
                for offset,equity,complete in [
                    (0,10000.0,True),(1,10500.0,True),(2,9500.0,True),(3,9000.0,False)
                ]:
                    session.add(PortfolioSnapshot(
                        equity=equity,available_balance=equity,realized_pnl=0,
                        unrealized_pnl=0,exposure_pct=0,daily_loss_pct=0,
                        open_positions=0,marking_complete=complete,warnings_json="[]",
                        created_at=now+timedelta(minutes=offset),
                    ))
                await session.commit()
                result=await paper_portfolio_history(limit=10,session=session)
                assert result["snapshot_count"]==4
                assert result["complete_snapshot_count"]==3
                assert result["incomplete_snapshot_count"]==1
                assert [point["equity"] for point in result["points"]]==[10000,10500,9500,9000]
                assert result["max_drawdown_pct"]==pytest.approx(round((10500-9500)/10500*100,4))
                assert result["points"][-1]["marking_complete"] is False
        finally:
            await engine.dispose()
    asyncio.run(run())
