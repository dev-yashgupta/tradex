import asyncio

import pytest
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

from app.db import Base
from app.control import (
    get_system_control, control_snapshot, pause_system, resume_system,
    activate_kill_switch, reset_kill_switch, RESET_CONFIRMATION,
)


def test_system_control_defaults_to_enabled_paper_autonomy():
    async def run():
        engine=create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        sessions=async_sessionmaker(engine,expire_on_commit=False)
        try:
            async with sessions() as session:
                state=control_snapshot(await get_system_control(session))
                assert state["new_entries_allowed"] is True
                assert state["paused"] is False
                assert state["kill_switch"] is False
                assert state["live_trading_enabled"] is False
                assert state["monitoring_active"] is True
        finally:
            await engine.dispose()
    asyncio.run(run())


def test_pause_resume_round_trip_persists():
    async def run():
        engine=create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        sessions=async_sessionmaker(engine,expire_on_commit=False)
        try:
            async with sessions() as session:
                paused=await pause_system(session,"test pause")
                assert paused["paused"] is True
                assert paused["new_entries_allowed"] is False
                resumed=await resume_system(session)
                assert resumed["paused"] is False
                assert resumed["new_entries_allowed"] is True
                persisted=control_snapshot(await get_system_control(session))
                assert persisted["reason"] == ""
        finally:
            await engine.dispose()
    asyncio.run(run())


def test_kill_switch_is_latched_and_reset_does_not_auto_resume():
    async def run():
        engine=create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        sessions=async_sessionmaker(engine,expire_on_commit=False)
        try:
            async with sessions() as session:
                killed=await activate_kill_switch(session,"test emergency stop")
                assert killed["kill_switch"] is True
                assert killed["paused"] is True
                assert killed["new_entries_allowed"] is False
                with pytest.raises(ValueError,match="latched"):
                    await resume_system(session)
                with pytest.raises(ValueError,match="Explicit confirmation"):
                    await reset_kill_switch(session,"RESET")
                reset=await reset_kill_switch(session,RESET_CONFIRMATION)
                assert reset["kill_switch"] is False
                assert reset["paused"] is True
                assert reset["new_entries_allowed"] is False
                resumed=await resume_system(session)
                assert resumed["new_entries_allowed"] is True
        finally:
            await engine.dispose()
    asyncio.run(run())


def test_pause_and_kill_control_survives_new_database_session():
    async def run():
        engine=create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        sessions=async_sessionmaker(engine,expire_on_commit=False)
        try:
            async with sessions() as session:
                await activate_kill_switch(session,"latched state")
            async with sessions() as session:
                state=control_snapshot(await get_system_control(session))
                assert state["kill_switch"] is True
                assert state["paused"] is True
                assert state["reason"] == "latched state"
        finally:
            await engine.dispose()
    asyncio.run(run())


def test_paused_autonomous_cycle_returns_before_market_or_ai_calls(monkeypatch):
    from app.autonomous import run_autonomous_cycle
    from app.market import BinancePublicMarket

    async def forbidden_scan(self):
        raise AssertionError("market scan must not run while paused")

    monkeypatch.setattr(BinancePublicMarket,"scan",forbidden_scan)

    async def run():
        engine=create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        sessions=async_sessionmaker(engine,expire_on_commit=False)
        try:
            async with sessions() as session:
                await pause_system(session,"test pause before scan")
                result=await run_autonomous_cycle(session,analytics=None)
                assert result["status"] == "paused"
                assert result["new_entries_allowed"] is False
                assert result["control"]["monitoring_active"] is True
        finally:
            await engine.dispose()
    asyncio.run(run())


def test_kill_switch_blocks_autonomous_cycle_before_exchange_calls(monkeypatch):
    from app.autonomous import run_autonomous_cycle
    from app.market import BinancePublicMarket

    async def forbidden_scan(self):
        raise AssertionError("market scan must not run while kill switch is active")
    monkeypatch.setattr(BinancePublicMarket,"scan",forbidden_scan)

    async def run():
        engine=create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        sessions=async_sessionmaker(engine,expire_on_commit=False)
        try:
            async with sessions() as session:
                await activate_kill_switch(session,"test kill")
                result=await run_autonomous_cycle(session,analytics=None)
                assert result["status"] == "kill_switch_active"
                assert result["new_entries_allowed"] is False
                assert result["control"]["monitoring_active"] is True
        finally:
            await engine.dispose()
    asyncio.run(run())


def test_entry_permit_is_granted_only_when_controls_allow_new_entries():
    from app.control import acquire_entry_permit

    async def run():
        engine=create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        sessions=async_sessionmaker(engine,expire_on_commit=False)
        try:
            async with sessions() as session:
                assert await acquire_entry_permit(session) is True
                await session.rollback()
                await pause_system(session,"permit denial test")
                assert await acquire_entry_permit(session) is False
                await resume_system(session)
                await activate_kill_switch(session,"permit kill test")
                assert await acquire_entry_permit(session) is False
        finally:
            await engine.dispose()
    asyncio.run(run())


def test_kill_switch_changed_during_ai_review_blocks_the_proposed_entry(monkeypatch, tmp_path):
    from decimal import Decimal
    from types import SimpleNamespace
    from sqlalchemy import select

    import app.autonomous as autonomous_module
    from app.db import PaperOrder
    from app.market import BinancePublicMarket, BinancePublicFuturesMarket
    from app.control import activate_kill_switch

    db_path = tmp_path / "permit-race.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    class FakeAnalytics:
        async def warmup(self, spot_symbols, futures_symbols):
            return 0
        def snapshot(self, market=None, include_inactive=False):
            if market != "spot":
                return []
            return [{
                "market":"spot","symbol":"BTCUSDT","signal":"long_watch","signal_fresh":True,
                "features":{
                    "signal_fresh":True,"spread_bps":1.0,"best_bid":99.99,"best_ask":100.0,
                    "long_score":90,"last_book_at":"2026-11-30T10:00:00+00:00",
                    "last_candle_at":"2026-11-30T10:00:00+00:00",
                },
            }]

    class FakeOrchestrator:
        async def run_cycle(self, *args, **kwargs):
            # Simulate an operator hitting Kill Switch while the model is reasoning.
            async with sessions() as control_session:
                await activate_kill_switch(control_session, "operator pressed kill during AI review")
            return {
                "status":"completed","cycle_id":"race-cycle","summary":"Proposal generated",
                "tool_proposal":{
                    "symbol":"BTCUSDT","side":"buy","market":"spot","entry_price":100.0,
                    "stop_loss":99.0,"take_profit":102.0,"quantity":1.0,"leverage":1,
                    "thesis":"fresh signal proposal used to test in-flight operator kill switch",
                    "confidence":0.9,"horizon_minutes":5,
                },
                "agent_traces":[],"specialists":[],
            }

    async def empty_spot_scan(self, limit=None):
        return []
    async def empty_futures_scan(self, limit=None):
        return []
    async def last_price(self, symbol):
        return 100.0

    rules = SimpleNamespace(
        market="spot",symbol="BTCUSDT",status="TRADING",contract_type=None,
        tick_size=Decimal("0.01"),min_price=Decimal("0.01"),max_price=Decimal("0"),
        step_size=Decimal("0.001"),min_qty=Decimal("0.001"),max_qty=Decimal("1000"),
        min_notional=Decimal("5"),max_notional=None,quantity_filter="LOT_SIZE",
    )

    monkeypatch.setattr(BinancePublicMarket,"scan",empty_spot_scan)
    monkeypatch.setattr(BinancePublicFuturesMarket,"scan",empty_futures_scan)
    monkeypatch.setattr(BinancePublicMarket,"get_last_price",last_price)
    monkeypatch.setattr(autonomous_module,"get_symbol_rules",lambda *args,**kwargs: _async_return(rules))
    monkeypatch.setattr(autonomous_module,"OrbitOrchestrator",FakeOrchestrator)

    async def run():
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        try:
            async with sessions() as session:
                result = await autonomous_module.run_autonomous_cycle(session, FakeAnalytics())
                assert result["execution"]["status"] == "blocked_by_operator_control"
                assert result["control"]["new_entries_allowed"] is False
                assert result["control"]["kill_switch"] is True
                rows = (await session.execute(select(PaperOrder))).scalars().all()
                assert rows == []
            async with sessions() as control_session:
                state = control_snapshot(await get_system_control(control_session))
                assert state["kill_switch"] is True
                assert state["paused"] is True
        finally:
            await engine.dispose()

    async def _async_return(value):
        return value

    asyncio.run(run())
