from app.orchestrator import _compact_live_signals


def test_compact_live_signals_keep_depth_summary_but_remove_raw_levels():
    signals = [{
        "market": "spot",
        "symbol": "BTCUSDT",
        "signal": "long_watch",
        "features": {
            "depth_imbalance": 0.2,
            "depth_age_seconds": 0.15,
            "depth_bid_quote": 100_000,
            "depth_ask_quote": 80_000,
            "depth_bids": [[100, 10], [99.9, 12]],
            "depth_asks": [[100.1, 8], [100.2, 9]],
        },
    }]
    compact = _compact_live_signals(signals, 16)
    features = compact[0]["features"]
    assert features["depth_imbalance"] == 0.2
    assert features["depth_age_seconds"] == 0.15
    assert "depth_bids" not in features
    assert "depth_asks" not in features
    # The execution snapshot remains untouched for the deterministic fill gate.
    assert len(signals[0]["features"]["depth_bids"]) == 2


def test_compact_live_signals_respects_limit():
    assert len(_compact_live_signals([{"symbol": str(i)} for i in range(5)], 2)) == 2
