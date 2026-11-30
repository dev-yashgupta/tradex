from sqlalchemy.ext.asyncio import AsyncSession
from app.db import PaperOrder
from app.schemas import TradeProposal, RiskDecision

async def execute_paper(session: AsyncSession, proposal: TradeProposal, decision: RiskDecision) -> PaperOrder:
    if not decision.approved:
        raise ValueError("Risk guardian rejected proposal: " + "; ".join(decision.reasons))
    order = PaperOrder(
        symbol=proposal.symbol, side=proposal.side, quantity=proposal.quantity,
        entry_price=proposal.entry_price, stop_loss=proposal.stop_loss,
        take_profit=proposal.take_profit, status="open"
    )
    session.add(order)
    await session.commit()
    await session.refresh(order)
    return order
