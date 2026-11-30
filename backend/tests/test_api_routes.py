def test_specific_walk_forward_routes_precede_generic_backtest_id_route():
    from app.main import app

    paths = [getattr(route, "path", "") for route in app.routes]
    generic_index = paths.index("/api/backtests/{backtest_id}")
    recent_index = paths.index("/api/backtests/walk-forward/recent")
    detail_index = paths.index("/api/backtests/walk-forward/{walk_forward_id}")
    assert recent_index < generic_index
    assert detail_index < generic_index


def test_system_control_routes_are_registered():
    from app.main import app

    paths = {getattr(route, "path", "") for route in app.routes}
    assert "/api/system/control" in paths
    assert "/api/system/pause" in paths
    assert "/api/system/resume" in paths
    assert "/api/system/kill-switch" in paths
    assert "/api/system/reset-kill-switch" in paths


def test_ai_usage_and_trace_routes_are_registered_once():
    from app.main import app

    paths = [getattr(route,"path","") for route in app.routes]
    assert paths.count("/api/ai/traces") == 1
    assert paths.count("/api/ai/usage") == 1


def test_portfolio_history_endpoint_is_registered():
    from app.main import app
    paths = [getattr(route,"path","") for route in app.routes]
    assert paths.count("/api/paper/portfolio/history") == 1
