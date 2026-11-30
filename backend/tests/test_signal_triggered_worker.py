from app.main import _signal_trigger_key


def _signal(symbol="BTCUSDT", candle="2026-12-01T10:00:00+00:00", fresh=True):
    return {
        "market": "spot",
        "symbol": symbol,
        "signal": "long_watch",
        "signal_fresh": fresh,
        "features": {
            "signal_fresh": fresh,
            "last_candle_at": candle,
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
