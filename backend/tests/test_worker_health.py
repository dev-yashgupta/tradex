import asyncio

from app.main import app, health, _worker_status_update


def test_worker_health_reports_success_error_and_recovery(monkeypatch):
    monkeypatch.setattr(app.state, "worker_status", {}, raising=False)
    monkeypatch.setattr(app.state, "background_tasks", [], raising=False)

    _worker_status_update("paper_position_monitor", "running")
    running = asyncio.run(health())
    assert running["status"] == "ok"
    assert running["worker_status"]["paper_position_monitor"]["state"] == "running"

    _worker_status_update("paper_position_monitor", "error", error_type="OperationalError")
    degraded = asyncio.run(health())
    item = degraded["worker_status"]["paper_position_monitor"]
    assert degraded["status"] == "degraded"
    assert item["consecutive_failures"] == 1
    assert item["last_error"] == "OperationalError"
    assert item["last_failure_at"] is not None

    _worker_status_update("paper_position_monitor", "ok", spot_positions_closed=1, futures_positions_closed=0)
    recovered = asyncio.run(health())
    item = recovered["worker_status"]["paper_position_monitor"]
    assert recovered["status"] == "ok"
    assert item["consecutive_failures"] == 0
    assert item["last_error"] is None
    assert item["last_success_at"] is not None
    assert item["spot_positions_closed"] == 1
    assert item["last_success_age_seconds"] is not None
