"""Liveness, readiness, structured errors and application wiring."""

from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from delever_visitors import __version__
from delever_visitors.api.app import create_app
from delever_visitors.api.dependencies import get_optional_database, get_run_service
from delever_visitors.core.errors import DatabaseUnavailableError
from delever_visitors.core.settings import Settings


class FakeDatabase:
    def __init__(self, *, reachable: bool) -> None:
        self.reachable = reachable

    async def ping(self) -> None:
        if not self.reachable:
            raise DatabaseUnavailableError("The database is not reachable")


class ExplodingRunService:
    """Raises errors that must never leak details to clients."""

    def __init__(self, error: Exception) -> None:
        self._error = error

    async def get_run(self, run_id: str) -> Any:
        raise self._error


# --- Health -----------------------------------------------------------------------------


def test_liveness_needs_no_database(client: TestClient) -> None:
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": __version__}


def test_readiness_without_configured_database(client: TestClient) -> None:
    response = client.get("/ready")

    assert response.status_code == 503
    assert response.json() == {"status": "unavailable", "database": "not_configured"}


def test_readiness_with_unreachable_database(app: FastAPI) -> None:
    app.dependency_overrides[get_optional_database] = lambda: FakeDatabase(reachable=False)

    with TestClient(app) as client:
        response = client.get("/ready")

    assert response.status_code == 503
    assert response.json() == {"status": "unavailable", "database": "unreachable"}


def test_readiness_with_reachable_database(app: FastAPI) -> None:
    app.dependency_overrides[get_optional_database] = lambda: FakeDatabase(reachable=True)

    with TestClient(app) as client:
        response = client.get("/ready")

    assert response.status_code == 200
    assert response.json() == {"status": "ready", "database": "ok"}


# --- Database configuration ----------------------------------------------------------------


def test_database_endpoints_answer_503_when_not_configured() -> None:
    app = create_app(Settings(app_env="test", log_level="WARNING"))  # no overrides

    with TestClient(app) as client:
        response = client.get("/api/v1/runs")

    assert response.status_code == 503
    error = response.json()["error"]
    assert error["code"] == "database_not_configured"
    assert "DATABASE_URL" in error["message"]


# --- Error format ------------------------------------------------------------------------


def test_unknown_route_uses_structured_error(client: TestClient) -> None:
    response = client.get("/api/v1/nowhere")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


def test_method_not_allowed_uses_structured_error(client: TestClient) -> None:
    response = client.delete("/api/v1/runs")

    assert response.status_code == 405
    assert response.json()["error"]["code"] == "method_not_allowed"


def test_unexpected_errors_hide_details(app: FastAPI) -> None:
    error = RuntimeError("secret internal detail")
    app.dependency_overrides[get_run_service] = lambda: ExplodingRunService(error)

    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/api/v1/runs/demo1")

    assert response.status_code == 500
    assert response.json() == {
        "error": {"code": "internal_error", "message": "Internal server error"}
    }
    assert "secret" not in response.text
    assert "Traceback" not in response.text


def test_database_failures_map_to_503_without_sql(app: FastAPI) -> None:
    error = OperationalError(
        "SELECT secret_column FROM analysis_runs", {}, Exception("password=hunter2")
    )
    app.dependency_overrides[get_run_service] = lambda: ExplodingRunService(error)

    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/api/v1/runs/demo1")

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "database_unavailable"
    assert "secret_column" not in response.text
    assert "hunter2" not in response.text


def test_validation_errors_do_not_echo_input(client: TestClient) -> None:
    response = client.post(
        "/api/v1/runs", json={"run_id": "demo1", "mode": "recorded", "token": "do-not-echo"}
    )

    assert response.status_code == 422
    body = response.json()["error"]
    assert body["code"] == "validation_error"
    assert body["details"][0]["loc"] == ["body", "token"]
    assert "do-not-echo" not in response.text


# --- Wiring ------------------------------------------------------------------------------


def test_cors_allows_configured_origin(client: TestClient) -> None:
    response = client.options(
        "/api/v1/runs",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "POST",
        },
    )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://localhost:5173"


def test_cors_rejects_unknown_origin(client: TestClient) -> None:
    response = client.options(
        "/api/v1/runs",
        headers={"Origin": "http://evil.test", "Access-Control-Request-Method": "POST"},
    )

    assert "access-control-allow-origin" not in response.headers


def test_openapi_documents_every_endpoint(client: TestClient) -> None:
    paths = client.get("/openapi.json").json()["paths"]

    assert set(paths) >= {
        "/health",
        "/ready",
        "/api/v1/runs",
        "/api/v1/runs/{run_id}",
        "/api/v1/runs/{run_id}/events",
    }
    assert {"get", "patch"} <= set(paths["/api/v1/runs/{run_id}"])
    assert {"get", "post"} <= set(paths["/api/v1/runs/{run_id}/events"])
