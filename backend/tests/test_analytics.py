from app.analytics import MarketAnalytics


def test_stream_analytics_produces_long_watch_from_confirming_features():
    analytics = MarketAnalytics()
    # Mildly rising closes with small alternating pullbacks keep RSI away from the overbought cutoff.
    for i in range(21):
        close = 100 + i * 0.05 + (0.10 if i % 2 else 0)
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
    assert signals[0]["features"]["rsi_14"] is not None


def test_analytics_exposes_latest_futures_mark_events():
    analytics = MarketAnalytics()
    event = {"type":"market_event","market":"futures_market","symbol":"BTCUSDT","kind":"mark_price",
             "payload":{"mark_price":100.0,"funding_rate":0.0001,"next_funding_time":123456}}
    analytics.ingest(event)
    latest = analytics.market_event_snapshot()
    assert latest[0]["kind"] == "mark_price"
    assert latest[0]["symbol"] == "BTCUSDT"
