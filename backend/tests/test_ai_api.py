import asyncio

from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

from app.db import Base, AIAgentTrace
from app.main import ai_agent_traces, ai_usage_summary


def test_ai_usage_and_trace_endpoints_aggregate_persisted_agent_calls():
    async def run():
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with sessions() as session:
                session.add_all([
                    AIAgentTrace(
                        cycle_id="cycle-1",agent="chief_orchestrator",provider="google",
                        model="gemini-3.8-flash",status="ok",prompt_chars=500,duration_ms=1200,
                        input_tokens=1000,output_tokens=400,total_tokens=1400,
                        estimated_cost_usd=0.002,summary="Completed",error_type="",
                    ),
                    AIAgentTrace(
                        cycle_id="cycle-1",agent="market_context_analyst",provider="deepseek",
                        model="deepseek-flash",status="timeout",prompt_chars=300,duration_ms=30000,
                        input_tokens=None,output_tokens=None,total_tokens=None,
                        estimated_cost_usd=None,summary="Timed out",error_type="TimeoutError",
                    ),
                ])
                await session.commit()

                traces = await ai_agent_traces(limit=10,cycle_id="cycle-1",session=session)
                assert len(traces) == 2
                assert all(item["cycle_id"] == "cycle-1" for item in traces)
                usage = await ai_usage_summary(limit=10,session=session)
                assert usage["totals"]["calls"] == 2
                assert usage["totals"]["successes"] == 1
                assert usage["totals"]["timeouts"] == 1
                assert usage["totals"]["total_tokens"] == 1400
                assert usage["totals"]["estimated_cost_usd"] is None
                assert usage["totals"]["partial_cost_estimate_usd"] == 0.002
                assert usage["cost_estimate_partial"] is True
                assert usage["providers"]["google"]["input_tokens"] == 1000
                assert usage["providers"]["deepseek"]["timeouts"] == 1
        finally:
            await engine.dispose()
    asyncio.run(run())
