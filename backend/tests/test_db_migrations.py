import asyncio

from sqlalchemy.ext.asyncio import create_async_engine

from app.db import migrate_sqlite_schema


def test_legacy_sqlite_paper_ledgers_receive_additive_futures_funding_migrations():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        try:
            async with engine.begin() as connection:
                await connection.exec_driver_sql("""
                    CREATE TABLE paper_orders (
                        id INTEGER PRIMARY KEY, symbol VARCHAR(30), side VARCHAR(10),
                        quantity FLOAT, entry_price FLOAT, stop_loss FLOAT, take_profit FLOAT,
                        status VARCHAR(20), created_at DATETIME
                    )
                """)
                await connection.exec_driver_sql("""
                    CREATE TABLE futures_paper_positions (
                        id INTEGER PRIMARY KEY, symbol VARCHAR(30), side VARCHAR(10),
                        quantity FLOAT, leverage INTEGER, entry_price FLOAT, mark_price FLOAT,
                        stop_loss FLOAT, take_profit FLOAT, initial_margin FLOAT,
                        maintenance_margin_rate FLOAT, estimated_liquidation_price FLOAT,
                        unrealized_pnl FLOAT, created_at DATETIME
                    )
                """)
                await migrate_sqlite_schema(connection)
                spot_columns = {
                    row[1] for row in (await connection.exec_driver_sql("PRAGMA table_info(paper_orders)")).fetchall()
                }
                futures_columns = {
                    row[1] for row in (await connection.exec_driver_sql("PRAGMA table_info(futures_paper_positions)")).fetchall()
                }
                assert {"market","exit_price","realized_pnl","fees_paid","closed_at"} <= spot_columns
                assert {"funding_paid","funding_rate","next_funding_time","last_funding_time",
                        "status","exit_price","exit_reason","closed_at","fees_paid"} <= futures_columns
        finally:
            await engine.dispose()
    asyncio.run(run())
