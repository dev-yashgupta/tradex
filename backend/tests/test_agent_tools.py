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


def _fresh_long_signal():
    from datetime import datetime, timezone
    stamp = datetime.now(timezone.utc).isoformat()
    return {"market":"spot","symbol":"BTCUSDT","signal":"long_watch","signal_fresh":True,
        "last_book_at":stamp,"last_candle_at":stamp,"age_seconds":0,"book_age_seconds":0,
        "candle_age_seconds":0,"features":{"signal_fresh":True,"mark_fresh":True,"long_score":85,
            "spread_bps":1.2,"best_bid":99.99,"best_ask":100.01}}


def test_spot_proposal_requires_fresh_orderbook_and_closed_candle(monkeypatch):
    import app.agent_tools as agent_tools

    class FakeResponse:
        def raise_for_status(self):
            return None
        def json(self):
            return {"symbol":"BTCUSDT","price":"100"}

    class FakeClient:
        def __init__(self, timeout):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False
        def get(self, *args, **kwargs):
            return FakeResponse()

    monkeypatch.setattr(agent_tools.httpx, "Client", FakeClient)
    pending = []
    tools = build_tools(pending, [_fresh_long_signal()])
    submit = next(x for x in tools if x.__name__ == "submit_paper_trade_proposal_tool")
    result = submit("BTCUSDT","buy",100.01,99.5,101.5,1,"fresh signal paper test thesis",0.8)
    assert result["accepted"] is True
    assert len(pending) == 1
    assert pending[0]["entry_price"] == 100.01


def test_spot_proposal_rejects_stale_book_even_when_trade_tick_is_recent(monkeypatch):
    from datetime import datetime, timezone, timedelta
    import app.agent_tools as agent_tools

    stale = _fresh_long_signal()
    stale["last_book_at"] = (datetime.now(timezone.utc) - timedelta(seconds=60)).isoformat()
    pending = []
    tools = build_tools(pending, [stale])
    submit = next(x for x in tools if x.__name__ == "submit_paper_trade_proposal_tool")
    result = submit("BTCUSDT","buy",100,99.5,101.5,1,"stale signal paper test thesis",0.8)
    assert result["accepted"] is False
    assert "Order-book quote is stale" in result["reason"]
    assert not pending


def test_futures_proposal_rejects_stale_mark_even_with_fresh_book_and_candle():
    from datetime import datetime, timezone, timedelta

    stamp = datetime.now(timezone.utc)
    fresh = {
        "market":"futures_market","symbol":"BTCUSDT","signal":"long_watch","signal_fresh":True,
        "last_book_at":stamp.isoformat(),"last_candle_at":stamp.isoformat(),
        "last_mark_at":(stamp-timedelta(seconds=30)).isoformat(),
        "features":{"signal_fresh":True,"mark_fresh":False,"long_score":90,"spread_bps":1.0,
                    "best_bid":99.99,"best_ask":100.01},
    }
    pending = []
    tools = build_tools(pending, [fresh])
    submit = next(x for x in tools if x.__name__=="submit_futures_paper_proposal_tool")
    result = submit("BTCUSDT","long",100.01,99.0,102.0,1,2,
                    "fresh Futures quote but intentionally stale mark thesis",0.9)
    assert result["accepted"] is False
    assert "Futures mark price is stale" in result["reason"]
    assert not pending


def test_futures_proposal_entry_uses_best_ask_and_retains_mark_reference(monkeypatch):
    from datetime import datetime, timezone
    import app.agent_tools as agent_tools

    stamp = datetime.now(timezone.utc).isoformat()
    fresh = {
        "market":"futures_market","symbol":"BTCUSDT","signal":"long_watch","signal_fresh":True,
        "last_book_at":stamp,"last_candle_at":stamp,"last_mark_at":stamp,
        "features":{"signal_fresh":True,"mark_fresh":True,"long_score":90,"spread_bps":1.0,
                    "best_bid":99.99,"best_ask":100.01},
    }
    class FakeResponse:
        def raise_for_status(self):
            return None
        def json(self):
            return {"symbol":"BTCUSDT","markPrice":"100.0","lastFundingRate":"0.0001",
                    "nextFundingTime":1999999999999}
    class FakeClient:
        def __init__(self, timeout): pass
        def __enter__(self): return self
        def __exit__(self,*args): return False
        def get(self,*args,**kwargs): return FakeResponse()
    monkeypatch.setattr(agent_tools.httpx,"Client",FakeClient)
    pending=[]
    tools=build_tools(pending,[fresh])
    submit=next(x for x in tools if x.__name__=="submit_futures_paper_proposal_tool")
    result=submit("BTCUSDT","long",100.01,99.0,102.0,1,2,
                  "Futures best ask entry with fresh mark reference",0.9)
    assert result["accepted"] is True
    assert pending[0]["entry_price"] == 100.01
    assert pending[0]["funding_rate"] == 0.0001
    assert pending[0]["next_funding_time"] == 1999999999999
