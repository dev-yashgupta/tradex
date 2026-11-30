from app.analytics import MarketAnalytics


def test_stream_analytics_produces_long_watch_from_confirming_features():
    analytics = MarketAnalytics()
    # Mildly rising closes with small alternating pullbacks keep RSI away from the overbought cutoff.
    for i in range(21):
        close = 100 + i * 0.05 + (0.12 if i % 2 else 0)
        payload = {"is_closed": True, "open": close-0.02, "high": close+0.03,
                   "low": close-0.04, "close": close, "volume": 2.0 if i == 20 else 1.0,
                   "open_time": i * 60000}
        analytics.ingest({"type":"market_event","market":"spot","symbol":"BTCUSDT",
                          "kind":"kline","payload":payload})
    analytics.ingest({"type":"market_event","market":"spot","symbol":"BTCUSDT",
                      "kind":"book_ticker","payload":{"bid":101.0,"ask":101.01,
                      "book_imbalance":0.3,"spread_bps":0.99}})
    analytics.ingest({"type":"market_event","market":"spot","symbol":"BTCUSDT",
                      "kind":"agg_trade","payload":{"aggressor":"buy","quote_quantity":100}})
    analytics.ingest({"type":"market_event","market":"spot","symbol":"BTCUSDT",
                      "kind":"agg_trade","payload":{"aggressor":"sell","quote_quantity":10}})
    signals = analytics.snapshot(market="spot")
    assert signals
    assert signals[0]["symbol"] == "BTCUSDT"
    assert signals[0]["signal"] == "long_watch"
    assert signals[0]["features"]["spread_bps"] < 8
    assert signals[0]["features"]["best_bid"] == 101.0
    assert signals[0]["features"]["best_ask"] == 101.01
    assert signals[0]["features"]["rsi_14"] is not None


def test_analytics_exposes_latest_futures_mark_events():
    analytics = MarketAnalytics()
    event = {"type":"market_event","market":"futures_market","symbol":"BTCUSDT","kind":"mark_price",
             "payload":{"mark_price":100.0,"funding_rate":0.0001,"next_funding_time":123456}}
    analytics.ingest(event)
    latest = analytics.market_event_snapshot()
    assert latest[0]["kind"] == "mark_price"
    assert latest[0]["symbol"] == "BTCUSDT"

def test_historical_warmup_does_not_mark_feed_as_live(monkeypatch):
    import asyncio
    import time
    import app.analytics as analytics_module

    now_ms = int(time.time() * 1000)
    rows = [[i*60000, "100", "101", "99", "100.5", "10", i*60000+59999,
             "1000", 10, "5", "500", "0"] for i in range(30)]

    class FakeResponse:
        def raise_for_status(self):
            return None
        def json(self):
            return rows

    class FakeClient:
        def __init__(self, timeout):
            self.timeout = timeout
        async def __aenter__(self):
            return self
        async def __aexit__(self, *args):
            return False
        async def get(self, url, params):
            return FakeResponse()

    monkeypatch.setattr(analytics_module.httpx, "AsyncClient", FakeClient)
    engine = MarketAnalytics()
    warmed = asyncio.run(engine.warmup(["BTCUSDT"], []))
    assert warmed == 30
    state = engine.states["spot:BTCUSDT"]
    assert len(state["candles"]) == 30
    assert state["last_event_epoch"] == 0
    assert engine.snapshot(market="spot") == []


def _seed_closed_candles_and_book(analytics):
    for i in range(21):
        close = 100 + i * 0.05 + (0.12 if i % 2 else 0)
        analytics.ingest({"type":"market_event","market":"spot","symbol":"BTCUSDT","kind":"kline",
            "payload":{"is_closed":True,"open":close-0.02,"high":close+0.03,"low":close-0.04,
                "close":close,"volume":2.0 if i==20 else 1.0,"open_time":i*60000}})
    analytics.ingest({"type":"market_event","market":"spot","symbol":"BTCUSDT","kind":"book_ticker",
        "payload":{"bid":101.0,"ask":101.01,"book_imbalance":0.3,"spread_bps":0.99}})


def test_recent_trade_tick_cannot_refresh_stale_order_book(monkeypatch):
    import app.analytics as analytics_module
    clock = {"now": 1000.0}
    monkeypatch.setattr(analytics_module.time, "time", lambda: clock["now"])
    analytics = MarketAnalytics()
    _seed_closed_candles_and_book(analytics)
    assert analytics.snapshot(market="spot")
    clock["now"] += 25.0
    analytics.ingest({"type":"market_event","market":"spot","symbol":"BTCUSDT","kind":"agg_trade",
        "payload":{"price":101.0,"quote_quantity":25.0,"aggressor":"buy"}})
    assert analytics.snapshot(market="spot") == []


def test_fresh_order_book_cannot_refresh_stale_closed_candle(monkeypatch):
    import app.analytics as analytics_module
    clock = {"now": 1000.0}
    monkeypatch.setattr(analytics_module.time, "time", lambda: clock["now"])
    analytics = MarketAnalytics()
    _seed_closed_candles_and_book(analytics)
    assert analytics.snapshot(market="spot")
    clock["now"] += 160.0
    analytics.ingest({"type":"market_event","market":"spot","symbol":"BTCUSDT","kind":"book_ticker",
        "payload":{"bid":101.0,"ask":101.01,"book_imbalance":0.3,"spread_bps":0.99}})
    assert analytics.snapshot(market="spot") == []


def test_analytics_bounds_mark_cache_when_watchlist_rotates():
    analytics = MarketAnalytics(max_symbols=2)
    for symbol in ["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT"]:
        analytics.ingest({"type":"market_event","market":"futures_market","symbol":symbol,"kind":"mark_price",
            "payload":{"mark_price":100.0,"funding_rate":0.0001,"next_funding_time":123456}})
    assert len(analytics.states) <= 2
    assert len(analytics.latest_events) <= analytics.max_symbols * 2


def _seed_futures_book_candles_and_mark(analytics):
    for i in range(21):
        close = 100 + i * 0.05 + (0.12 if i % 2 else 0)
        analytics.ingest({"type":"market_event","market":"futures_market","symbol":"BTCUSDT","kind":"kline",
            "payload":{"is_closed":True,"open":close-0.02,"high":close+0.03,"low":close-0.04,
                "close":close,"volume":2.0 if i==20 else 1.0,"open_time":i*60000}})
    analytics.ingest({"type":"market_event","market":"futures_public","symbol":"BTCUSDT","kind":"book_ticker",
        "payload":{"bid":101.0,"ask":101.02,"book_imbalance":0.3,"spread_bps":1.98}})
    analytics.ingest({"type":"market_event","market":"futures_market","symbol":"BTCUSDT","kind":"mark_price",
        "payload":{"mark_price":101.01,"funding_rate":0.0001,"next_funding_time":123456}})


def test_futures_scalping_signal_requires_fresh_mark_price(monkeypatch):
    import app.analytics as analytics_module
    clock = {"now": 1000.0}
    monkeypatch.setattr(analytics_module.time, "time", lambda: clock["now"])
    analytics = MarketAnalytics()
    _seed_futures_book_candles_and_mark(analytics)
    signals = analytics.snapshot(market="futures_market")
    assert signals
    assert signals[0]["features"]["mark_fresh"] is True
    assert signals[0]["features"]["best_bid"] == 101.0
    assert signals[0]["features"]["best_ask"] == 101.02

    # Refresh book and candle, but deliberately do not refresh mark price.
    clock["now"] += 25.0
    analytics.ingest({"type":"market_event","market":"futures_public","symbol":"BTCUSDT","kind":"book_ticker",
        "payload":{"bid":101.0,"ask":101.02,"book_imbalance":0.3,"spread_bps":1.98}})
    assert analytics.snapshot(market="futures_market") == []


def test_futures_latest_event_cache_keeps_book_and_mark_bounded():
    analytics = MarketAnalytics(max_symbols=2)
    for symbol in ["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT"]:
        analytics.ingest({"type":"market_event","market":"futures_public","symbol":symbol,"kind":"book_ticker",
            "payload":{"bid":100,"ask":101,"book_imbalance":0.0,"spread_bps":100}})
        analytics.ingest({"type":"market_event","market":"futures_market","symbol":symbol,"kind":"mark_price",
            "payload":{"mark_price":100.5,"funding_rate":0.0001,"next_funding_time":123456}})
    assert len(analytics.states) <= 2
    assert len(analytics.latest_events) <= 6
    assert {item["kind"] for item in analytics.market_event_snapshot()} == {"book_ticker", "mark_price"}


def test_depth_snapshot_is_exposed_as_telemetry_without_changing_signal():
    from datetime import datetime, timezone
    analytics = MarketAnalytics()
    for index in range(25):
        analytics.ingest({
            "type": "market_event", "market": "spot", "symbol": "BTCUSDT",
            "kind": "kline", "received_at": datetime.now(timezone.utc).isoformat(),
            "payload": {"is_closed": True, "open_time": index * 60000,
                "open": 100, "high": 101, "low": 99, "close": 100 + index * 0.1, "volume": 10},
        })
    analytics.ingest({
        "type": "market_event", "market": "spot", "symbol": "BTCUSDT",
        "kind": "depth_snapshot", "received_at": datetime.now(timezone.utc).isoformat(),
        "payload": {"bid_quote_depth": 600, "ask_quote_depth": 400,
            "best_bid": 102, "best_ask": 103, "bids": [[102, 5]], "asks": [[103, 4]]},
    })
    state = analytics.states["spot:BTCUSDT"]
    assert state["depth"]["best_bid"] == 102
    assert state["features"]["depth_bid_quote"] == 600
    assert state["features"]["depth_ask_quote"] == 400
    assert state["features"]["depth_imbalance"] == 0.2
    assert state["features"]["depth_bids"] == [[102, 5]]
    assert state["features"]["depth_asks"] == [[103, 4]]
    assert state["features"]["depth_age_seconds"] is not None
