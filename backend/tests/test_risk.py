from app.schemas import TradeProposal
from app.risk import validate_proposal

def proposal(**kwargs):
    data = dict(symbol="BTCUSDT",side="buy",market="spot",entry_price=100,
                stop_loss=99,take_profit=102,quantity=1,thesis="Momentum setup for paper testing only",
                confidence=0.7,horizon_minutes=5)
    data.update(kwargs)
    return TradeProposal(**data)

def test_valid_paper_proposal_passes():
    result = validate_proposal(proposal(), 10000, 0)
    assert result.approved

def test_bad_long_stop_is_rejected():
    result = validate_proposal(proposal(stop_loss=101), 10000, 0)
    assert not result.approved

def test_futures_is_research_only():
    result = validate_proposal(proposal(market="futures"), 10000, 0)
    assert not result.approved

def test_position_over_risk_budget_rejected():
    result = validate_proposal(proposal(quantity=100), 10000, 0)
    assert not result.approved

def test_spot_leverage_above_one_is_rejected():
    result = validate_proposal(proposal(leverage=2), 10000, 0)
    assert not result.approved
    assert any("Spot paper positions must use 1x" in reason for reason in result.reasons)
