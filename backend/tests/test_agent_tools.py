from app.agent_tools import build_tools

def test_futures_proposal_is_rejected():
    pending=[]
    tools=build_tools(pending)
    submit=next(x for x in tools if x.__name__=="submit_paper_trade_proposal_tool")
    result=submit("BTCUSDT","buy",100,99,102,1,"test thesis",0.8,5,"futures")
    assert result["accepted"] is False
    assert not pending

def test_invalid_symbol_is_rejected():
    pending=[]
    tools=build_tools(pending)
    submit=next(x for x in tools if x.__name__=="submit_paper_trade_proposal_tool")
    result=submit("BTC/USDT","buy",100,99,102,1,"test thesis",0.8)
    assert result["accepted"] is False
