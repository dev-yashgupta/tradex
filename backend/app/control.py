"""Persistent autonomous paper-trading controls.

Pause and kill switch block new proposals only. Market data and open-position
monitors remain active so existing paper positions can still be managed.
"""
from datetime import datetime, timezone
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError

from app.db import SystemControl


class EntryPermitDenied(RuntimeError):
    """Raised when an operator pause/kill blocks a new paper position."""


CONTROL_ID = 1
RESET_CONFIRMATION = "RESET ORBIT"


async def get_system_control(session: AsyncSession) -> SystemControl:
    control = await session.get(SystemControl, CONTROL_ID)
    if control is not None:
        return control
    control = SystemControl(
        id=CONTROL_ID, paused=False, kill_switch=False, reason="",
        updated_at=datetime.now(timezone.utc),
    )
    session.add(control)
    try:
        await session.commit()
        await session.refresh(control)
        return control
    except IntegrityError:
        await session.rollback()
        existing = await session.get(SystemControl, CONTROL_ID)
        if existing is None:
            raise
        return existing


def control_snapshot(control: SystemControl) -> dict:
    allowed = not control.paused and not control.kill_switch
    return {
        "paused": bool(control.paused),
        "kill_switch": bool(control.kill_switch),
        "new_entries_allowed": allowed,
        "reason": control.reason or "",
        "updated_at": control.updated_at.isoformat() if control.updated_at else None,
        "monitoring_active": True,
        "live_trading_enabled": False,
    }


async def pause_system(session: AsyncSession, reason: str = "Paused by operator") -> dict:
    control = await get_system_control(session)
    control.paused = True
    control.reason = (reason or "Paused by operator")[:300]
    control.updated_at = datetime.now(timezone.utc)
    await session.commit()
    await session.refresh(control)
    return control_snapshot(control)


async def resume_system(session: AsyncSession) -> dict:
    control = await get_system_control(session)
    if control.kill_switch:
        raise ValueError("Kill switch is latched. Reset it explicitly before resuming.")
    control.paused = False
    control.reason = ""
    control.updated_at = datetime.now(timezone.utc)
    await session.commit()
    await session.refresh(control)
    return control_snapshot(control)


async def activate_kill_switch(session: AsyncSession, reason: str = "Emergency stop activated") -> dict:
    control = await get_system_control(session)
    control.paused = True
    control.kill_switch = True
    control.reason = (reason or "Emergency stop activated")[:300]
    control.updated_at = datetime.now(timezone.utc)
    await session.commit()
    await session.refresh(control)
    return control_snapshot(control)


async def reset_kill_switch(session: AsyncSession, confirmation: str) -> dict:
    if confirmation != RESET_CONFIRMATION:
        raise ValueError(f"Explicit confirmation required: type '{RESET_CONFIRMATION}'.")
    control = await get_system_control(session)
    control.kill_switch = False
    # Reset does not resume autonomous activity. Operator must press Resume separately.
    control.paused = True
    control.reason = "Kill switch reset; still paused pending operator resume"
    control.updated_at = datetime.now(timezone.utc)
    await session.commit()
    await session.refresh(control)
    return control_snapshot(control)



async def acquire_entry_permit(session: AsyncSession) -> bool:
    """Acquire a DB write barrier before creating a new paper position.

    The conditional UPDATE both rechecks the persisted control state and takes a
    database write lock held through the caller's subsequent order/position commit.
    A concurrent Pause/Kill therefore either wins first (permit denied), or waits
    until the already-authorized simulated entry transaction commits.
    """
    await get_system_control(session)
    result = await session.execute(
        update(SystemControl)
        .where(
            SystemControl.id == CONTROL_ID,
            SystemControl.paused.is_(False),
            SystemControl.kill_switch.is_(False),
        )
        .values(updated_at=SystemControl.updated_at)
        .execution_options(synchronize_session=False)
    )
    return result.rowcount == 1
