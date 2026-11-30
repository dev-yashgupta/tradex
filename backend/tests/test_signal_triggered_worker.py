from app.main import _signal_trigger_key, _is_dashboard_market_event, _compact_dashboard_signals


def _signal(symbol="BTCUSDT", candle="2026-12-01T10:00:00+00:00", fresh=True):
    return {
        "market": "spot",
        "symbol": symbol,
        "signal": "long_watch",
        "signal_fresh": fresh,
        "features": {
            "signal_fresh": fresh,
            "last_candle_at": candle,
            "depth_age_seconds": 0.1,
            "depth_bids": [[99.9, 10]],
            "depth_asks": [[100.1, 10]],
        },
    }


def test_signal_trigger_key_is_stable_and_sorted():
    first = [_signal("ETHUSDT"), _signal("BTCUSDT")]
    second = [_signal("BTCUSDT"), _signal("ETHUSDT")]
    assert _signal_trigger_key(first) == _signal_trigger_key(second)


def test_signal_trigger_key_changes_for_a_new_closed_candle():
    old = _signal_trigger_key([_signal(candle="2026-12-01T10:00:00+00:00")])
    new = _signal_trigger_key([_signal(candle="2026-12-01T10:01:00+00:00")])
    assert old != new


def test_signal_trigger_key_ignores_stale_or_unqualified_signals():
    assert _signal_trigger_key([_signal(fresh=False)]) is None
    no_candle = _signal()
    no_candle["features"].pop("last_candle_at")
    assert _signal_trigger_key([no_candle]) is None
    assert _signal_trigger_key([]) is None



def test_signal_trigger_key_ignores_missing_or_stale_depth():
    missing = _signal()
    missing["features"].pop("depth_bids")
    assert _signal_trigger_key([missing]) is None

    stale = _signal()
    stale["features"]["depth_age_seconds"] = 5.0
    # The configured max age defaults to two seconds, including the latency budget.
    assert _signal_trigger_key([stale]) is None



def test_dashboard_websocket_filters_raw_depth_snapshots_only():
    assert not _is_dashboard_market_event({
        "type": "market_event", "market": "futures_public",
        "symbol": "BTCUSDT", "kind": "depth_snapshot",
    })
    assert _is_dashboard_market_event({
        "type": "market_event", "market": "futures_public",
        "symbol": "BTCUSDT", "kind": "book_ticker",
    })
    assert _is_dashboard_market_event({"type": "feed_status", "feed": "futures_public"})



def test_dashboard_signal_summary_omits_depth_arrays_without_mutating_analytics():
    source = [{
        "symbol": "BTCUSDT",
        "features": {
            "depth_imbalance": 0.1,
            "depth_age_seconds": 0.2,
            "depth_bids": [[100, 1]],
            "depth_asks": [[101, 1]],
        },
    }]
    compact = _compact_dashboard_signals(source)
    assert compact[0]["features"]["depth_imbalance"] == 0.1
    assert "depth_bids" not in compact[0]["features"]
    assert "depth_asks" not in compact[0]["features"]
    assert source[0]["features"]["depth_bids"] == [[100, 1]]
