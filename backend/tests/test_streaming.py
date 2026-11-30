import asyncio

from app.streaming import build_stream_names, build_combined_url, normalize_market_message, MarketDataHub


def test_spot_stream_names_include_scalping_feeds():
    names=build_stream_names("spot",["BTCUSDT"])
    assert names==["btcusdt@bookTicker","btcusdt@depth20@100ms","btcusdt@aggTrade","btcusdt@kline_1m"]


def test_futures_streams_are_routed_by_category():
    public=build_stream_names("futures_public",["BTCUSDT"])
    market=build_stream_names("futures_market",["BTCUSDT"])
    assert public==["btcusdt@bookTicker","btcusdt@depth20@100ms"]
    assert "btcusdt@markPrice@1s" in market
    assert "btcusdt@aggTrade" in market
    assert "btcusdt@kline_1m" in market


def test_combined_stream_url_uses_combined_stream_path():
    url=build_combined_url("wss://stream.binance.com:9443",["btcusdt@aggTrade","ethusdt@bookTicker"])
    assert url.startswith("wss://stream.binance.com:9443/stream?streams=")
    assert "btcusdt@aggTrade/ethusdt@bookTicker" in url


def test_book_ticker_normalization_calculates_spread_and_imbalance():
    event=normalize_market_message("spot",{"stream":"btcusdt@bookTicker","data":{
        "u":1,"s":"BTCUSDT","b":"100","B":"3","a":"101","A":"1"}})
    assert event["kind"]=="book_ticker"
    assert event["payload"]["spread_bps"]>0
    assert event["payload"]["book_imbalance"]==0.5


def test_aggregate_trade_normalization_marks_aggressor():
    event=normalize_market_message("spot",{"stream":"btcusdt@aggTrade","data":{
        "e":"aggTrade","E":1,"s":"BTCUSDT","p":"100","q":"2","T":1,"m":False}})
    assert event["kind"]=="agg_trade"
    assert event["payload"]["aggressor"]=="buy"
    assert event["payload"]["quote_quantity"]==200


def test_futures_mark_price_normalization():
    event=normalize_market_message("futures_market",{"stream":"btcusdt@markPrice@1s","data":{
        "e":"markPriceUpdate","E":1,"s":"BTCUSDT","p":"100.5","i":"100","r":"0.0001","T":2}})
    assert event["kind"]=="mark_price"
    assert event["payload"]["funding_rate"]==0.0001


def test_hub_keeps_latest_and_bounds_subscriber_queue():
    async def run():
        hub=MarketDataHub(queue_size=2,history_size=3)
        queue=hub.subscribe()
        for i in range(4):
            await hub.publish({"type":"market_event","market":"spot","symbol":"BTCUSDT",
                "kind":"agg_trade","payload":{"quote_quantity":i+1,"aggressor":"buy"}})
        assert queue.qsize()==2
        assert len(hub.recent)==3
        assert "spot:BTCUSDT:agg_trade" in hub.latest
        hub.unsubscribe(queue)
    asyncio.run(run())


def test_hub_bounds_symbol_quote_and_trade_flow_caches():
    async def run():
        hub = MarketDataHub(queue_size=5, history_size=10, max_tracked_symbols=2)
        for symbol in ["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT"]:
            await hub.publish({"type":"market_event","market":"spot","symbol":symbol,"kind":"book_ticker",
                "payload":{"bid":100,"ask":101,"bid_qty":1,"ask_qty":1}})
            await hub.publish({"type":"market_event","market":"spot","symbol":symbol,"kind":"agg_trade",
                "payload":{"quote_quantity":10,"aggressor":"buy"}})
        assert len(hub._symbol_last_seen) <= 2
        assert len({":".join(key.split(":")[:2]) for key in hub.latest}) <= 2
        assert len(hub.trade_flow) <= 2
    asyncio.run(run())


def test_open_position_symbols_are_pinned_outside_the_top_volume_watchlist():
    async def run():
        from app.streaming import MarketDataSupervisor
        supervisor = MarketDataSupervisor()
        supervisor.base_spot_symbols = ["BTCUSDT", "ETHUSDT"]
        supervisor.base_futures_symbols = ["BTCUSDT"]
        await supervisor.set_priority_symbols(["XRPUSDT"], ["SOLUSDT"])
        assert supervisor.workers[0].symbols == ("BTCUSDT", "ETHUSDT", "XRPUSDT")
        assert supervisor.workers[1].symbols == ("BTCUSDT", "SOLUSDT")
        assert supervisor.workers[2].symbols == ("BTCUSDT", "SOLUSDT")

        # A subsequent normal watchlist refresh must preserve the open-position symbols.
        supervisor.base_spot_symbols = ["ETHUSDT"]
        supervisor.base_futures_symbols = ["ETHUSDT"]
        await supervisor._apply_watchlists()
        assert "XRPUSDT" in supervisor.workers[0].symbols
        assert "SOLUSDT" in supervisor.workers[1].symbols
    asyncio.run(run())

 

def test_depth_snapshot_normalization_supports_spot_and_futures_shapes():
    spot = normalize_market_message("spot", {"stream":"btcusdt@depth20@100ms","data":{
        "lastUpdateId":123,"bids":[["100","2"],["99","3"]],"asks":[["101","1"],["102","4"]]}})
    assert spot["kind"] == "depth_snapshot"
    assert spot["payload"]["best_bid"] == 100
    assert spot["payload"]["best_ask"] == 101
    assert spot["payload"]["bid_quote_depth"] == 497

    futures = normalize_market_message("futures_public", {"stream":"btcusdt@depth20@100ms","data":{
        "e":"depthUpdate","E":1,"s":"BTCUSDT","U":10,"u":12,
        "b":[["100","2"]],"a":[["101","1"]]}})
    assert futures["kind"] == "depth_snapshot"
    assert futures["payload"]["update_id"] == 12
    assert futures["payload"]["first_update_id"] == 10



def test_futures_depth_events_update_public_feed_health():
    async def run():
        hub = MarketDataHub()
        await hub.publish({
            "type": "market_event", "market": "futures_public", "symbol": "BTCUSDT",
            "kind": "depth_snapshot",
            "payload": {"bids": [[100, 1]], "asks": [[101, 1]]},
        })
        feeds = {item["feed"]: item for item in hub.status_snapshot()}
        assert feeds["futures_public"]["last_event_kind"] == "depth_snapshot"
        assert feeds["futures_market"].get("last_event_kind") is None
    asyncio.run(run())
