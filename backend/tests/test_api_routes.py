def test_specific_walk_forward_routes_precede_generic_backtest_id_route():
    from app.main import app

    paths = [getattr(route, "path", "") for route in app.routes]
    generic_index = paths.index("/api/backtests/{backtest_id}")
    recent_index = paths.index("/api/backtests/walk-forward/recent")
    detail_index = paths.index("/api/backtests/walk-forward/{walk_forward_id}")
    assert recent_index < generic_index
    assert detail_index < generic_index
