"""The Stage 5B.2 feature switch: off by default, 5B.1 behaviour unchanged."""

from fastapi.testclient import TestClient

from delever_visitors.api.app import create_app
from delever_visitors.core.settings import Settings

NEW_PATHS = {
    "/api/v1/runs/{run_id}/replay-sessions",
    "/api/v1/runs/{run_id}/replay-sessions/{session_id}",
    "/api/v1/runs/{run_id}/replay-sessions/{session_id}/incidents",
    "/api/v1/runs/{run_id}/incidents/{incident_id}/actions",
    "/api/v1/runs/{run_id}/analytics/queue",
    "/api/v1/runs/{run_id}/analytics/journeys",
    "/api/v1/runs/{run_id}/analytics/heatmap",
    "/api/v1/runs/{run_id}/media",
    "/api/v1/runs/{run_id}/cleaning-workflow",
}
OLD_PATHS = {
    f"/api/v1/runs/{{run_id}}/analytics/{name}"
    for name in ("overview", "tables", "incidents", "visitors", "timeseries")
}


def paths(enabled: bool) -> dict[str, object]:
    app = create_app(Settings(app_env="test", log_level="WARNING", enable_stage_5b2=enabled))
    with TestClient(app) as client:
        spec: dict[str, object] = client.get("/openapi.json").json()["paths"]
    return spec


def test_switch_is_off_by_default() -> None:
    assert Settings().enable_stage_5b2 is False
    spec = paths(False)

    assert not NEW_PATHS & set(spec)
    assert set(spec) >= OLD_PATHS


def test_switch_on_adds_routes_and_keeps_old_ones_identical() -> None:
    off, on = paths(False), paths(True)

    assert set(on) >= NEW_PATHS
    for path in OLD_PATHS:
        assert on[path] == off[path]


def test_disabled_routes_answer_404_without_touching_a_database() -> None:
    app = create_app(Settings(app_env="test", log_level="WARNING"))
    with TestClient(app) as client:
        response = client.post("/api/v1/runs/demo1/incidents/inc/actions", json={"session_id": "s"})

    assert response.status_code == 404


def test_enabled_routes_without_database_answer_503() -> None:
    app = create_app(Settings(app_env="test", log_level="WARNING", enable_stage_5b2=True))
    with TestClient(app) as client:
        board = client.get("/api/v1/runs/demo1/replay-sessions/s1/incidents")
        heat = client.get("/api/v1/runs/demo1/analytics/heatmap")

    assert board.status_code == heat.status_code == 503
    assert board.json()["error"]["code"] == "database_not_configured"


def test_cors_preflight_allows_post_from_the_frontend() -> None:
    app = create_app(Settings(app_env="test", log_level="WARNING", enable_stage_5b2=True))
    with TestClient(app) as client:
        response = client.options(
            "/api/v1/runs/demo1/incidents/inc/actions",
            headers={
                "Origin": "http://localhost:5173",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type",
            },
        )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://localhost:5173"


def test_cleaning_workflow_setting_is_read_only_and_off_by_default() -> None:
    base = {"app_env": "test", "log_level": "WARNING", "enable_stage_5b2": True}
    with TestClient(create_app(Settings(**base))) as client:  # type: ignore[arg-type]
        default = client.get("/api/v1/runs/demo1/cleaning-workflow")
    on = Settings(**base, enable_camera_verification=True, cleaning_verification_grace_ms=20_000)  # type: ignore[arg-type]
    with TestClient(create_app(on)) as client:
        enabled = client.get("/api/v1/runs/demo1/cleaning-workflow")

    assert default.status_code == 200
    assert default.json() == {"camera_verification_enabled": False, "verification_grace_ms": 30_000}
    assert enabled.json() == {"camera_verification_enabled": True, "verification_grace_ms": 20_000}
