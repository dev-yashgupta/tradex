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
                await reset_kill_switch(session,RESET_CONFIRMATION) if (await get_system_control(session)).kill_switch else None
                await resume_system(session)
                await activate_kill_switch(session,"permit kill test")
                assert await acquire_entry_permit(session) is False
        finally:
            await engine.dispose()
    asyncio.run(run())
