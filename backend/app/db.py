from datetime import datetime, timezone
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy import Column, Integer, String, Float, DateTime, Text, Boolean
from app.config import settings

engine = create_async_engine(settings.database_url, echo=False)
SessionLocal = async_sessionmaker(engine, expire_on_commit=False)

class Base(DeclarativeBase):
    pass

class AgentRun(Base):
    __tablename__ = "agent_runs"
    id = Column(Integer, primary_key=True)
    agent = Column(String(80), nullable=False)
    status = Column(String(20), nullable=False)
    summary = Column(Text, nullable=False)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)

class ProposalRecord(Base):
    __tablename__ = "proposals"
    id = Column(Integer, primary_key=True)
    symbol = Column(String(30), nullable=False)
    payload = Column(Text, nullable=False)
    status = Column(String(30), nullable=False)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)

class PaperOrder(Base):
    __tablename__ = "paper_orders"
    id = Column(Integer, primary_key=True)
    symbol = Column(String(30), nullable=False)
    side = Column(String(10), nullable=False)
    market = Column(String(20), default="spot", nullable=False)
    quantity = Column(Float, nullable=False)
    entry_price = Column(Float, nullable=False)
    stop_loss = Column(Float, nullable=False)
    take_profit = Column(Float, nullable=False)
    status = Column(String(20), default="open", nullable=False)
    exit_price = Column(Float, nullable=True)
    realized_pnl = Column(Float, nullable=True)
    fees_paid = Column(Float, default=0, nullable=False)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)
    closed_at = Column(DateTime, nullable=True)

async def migrate_sqlite_schema(conn):
    """Apply additive SQLite column migrations for existing local paper ledgers."""
    migrations_by_table = {
        "paper_orders": {
            "market": "ALTER TABLE paper_orders ADD COLUMN market VARCHAR(20) NOT NULL DEFAULT 'spot'",
            "exit_price": "ALTER TABLE paper_orders ADD COLUMN exit_price FLOAT",
            "realized_pnl": "ALTER TABLE paper_orders ADD COLUMN realized_pnl FLOAT",
            "fees_paid": "ALTER TABLE paper_orders ADD COLUMN fees_paid FLOAT NOT NULL DEFAULT 0",
            "closed_at": "ALTER TABLE paper_orders ADD COLUMN closed_at DATETIME",
        },
        "futures_paper_positions": {
            "realized_pnl": "ALTER TABLE futures_paper_positions ADD COLUMN realized_pnl FLOAT",
            "fees_paid": "ALTER TABLE futures_paper_positions ADD COLUMN fees_paid FLOAT NOT NULL DEFAULT 0",
            "funding_paid": "ALTER TABLE futures_paper_positions ADD COLUMN funding_paid FLOAT NOT NULL DEFAULT 0",
            "funding_rate": "ALTER TABLE futures_paper_positions ADD COLUMN funding_rate FLOAT NOT NULL DEFAULT 0",
            "next_funding_time": "ALTER TABLE futures_paper_positions ADD COLUMN next_funding_time INTEGER",
            "last_funding_time": "ALTER TABLE futures_paper_positions ADD COLUMN last_funding_time INTEGER",
            "status": "ALTER TABLE futures_paper_positions ADD COLUMN status VARCHAR(20) NOT NULL DEFAULT 'open'",
            "exit_price": "ALTER TABLE futures_paper_positions ADD COLUMN exit_price FLOAT",
            "exit_reason": "ALTER TABLE futures_paper_positions ADD COLUMN exit_reason VARCHAR(30)",
            "closed_at": "ALTER TABLE futures_paper_positions ADD COLUMN closed_at DATETIME",
        },
    }
    for table, migrations in migrations_by_table.items():
        result = await conn.exec_driver_sql(f"PRAGMA table_info({table})")
        columns = {row[1] for row in result.fetchall()}
        for column, statement in migrations.items():
            if column not in columns:
                await conn.exec_driver_sql(statement)


async def init_db():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        if settings.database_url.startswith("sqlite"):
            await migrate_sqlite_schema(conn)

async def get_session() -> AsyncSession:
    async with SessionLocal() as session:
        yield session


class FuturesPaperPosition(Base):
    __tablename__ = "futures_paper_positions"
    id = Column(Integer, primary_key=True)
    symbol = Column(String(30), nullable=False)
    side = Column(String(10), nullable=False)  # long / short
    quantity = Column(Float, nullable=False)
    leverage = Column(Integer, nullable=False)
    entry_price = Column(Float, nullable=False)
    mark_price = Column(Float, nullable=False)
    stop_loss = Column(Float, nullable=False)
    take_profit = Column(Float, nullable=False)
    initial_margin = Column(Float, nullable=False)
    maintenance_margin_rate = Column(Float, nullable=False)
    estimated_liquidation_price = Column(Float, nullable=False)
    unrealized_pnl = Column(Float, default=0, nullable=False)
    realized_pnl = Column(Float, nullable=True)
    fees_paid = Column(Float, default=0, nullable=False)
    funding_paid = Column(Float, default=0, nullable=False)
    funding_rate = Column(Float, default=0, nullable=False)
    next_funding_time = Column(Integer, nullable=True)
    last_funding_time = Column(Integer, nullable=True)
    status = Column(String(20), default="open", nullable=False)
    exit_price = Column(Float, nullable=True)
    exit_reason = Column(String(30), nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)
    closed_at = Column(DateTime, nullable=True)


class BacktestRun(Base):
    __tablename__ = "backtest_runs"
    id = Column(Integer, primary_key=True)
    symbol = Column(String(30), nullable=False)
    market = Column(String(20), nullable=False)
    strategy = Column(String(40), nullable=False)
    interval = Column(String(10), nullable=False)
    status = Column(String(20), default="completed", nullable=False)
    request_json = Column(Text, nullable=False)
    result_json = Column(Text, nullable=False)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)


class WalkForwardRun(Base):
    __tablename__ = "walk_forward_runs"
    id = Column(Integer, primary_key=True)
    symbol = Column(String(30), nullable=False)
    market = Column(String(20), nullable=False)
    interval = Column(String(10), nullable=False)
    status = Column(String(20), default="completed", nullable=False)
    request_json = Column(Text, nullable=False)
    result_json = Column(Text, nullable=False)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)


class SystemControl(Base):
    __tablename__ = "system_controls"
    id = Column(Integer, primary_key=True)
    paused = Column(Boolean, default=False, nullable=False)
    kill_switch = Column(Boolean, default=False, nullable=False)
    reason = Column(String(300), default="", nullable=False)
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc),
                        onupdate=lambda: datetime.now(timezone.utc), nullable=False)


class AIAgentTrace(Base):
    __tablename__ = "ai_agent_traces"
    id = Column(Integer, primary_key=True)
    cycle_id = Column(String(40), nullable=False, index=True)
    agent = Column(String(80), nullable=False)
    provider = Column(String(40), nullable=False)
    model = Column(String(120), nullable=False)
    status = Column(String(20), nullable=False)
    prompt_chars = Column(Integer, default=0, nullable=False)
    duration_ms = Column(Integer, default=0, nullable=False)
    input_tokens = Column(Integer, nullable=True)
    output_tokens = Column(Integer, nullable=True)
    total_tokens = Column(Integer, nullable=True)
    estimated_cost_usd = Column(Float, nullable=True)
    summary = Column(String(500), default="", nullable=False)
    error_type = Column(String(100), default="", nullable=False)
    request_id = Column(String(120), nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)


class PortfolioSnapshot(Base):
    __tablename__ = "portfolio_snapshots"
    id = Column(Integer, primary_key=True)
    equity = Column(Float, nullable=False)
    available_balance = Column(Float, nullable=False)
    realized_pnl = Column(Float, nullable=False)
    unrealized_pnl = Column(Float, nullable=False)
    exposure_pct = Column(Float, nullable=False)
    daily_loss_pct = Column(Float, nullable=False)
    open_positions = Column(Integer, nullable=False)
    marking_complete = Column(Boolean, nullable=False)
    warnings_json = Column(Text, default="[]", nullable=False)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), nullable=False, index=True)
