"""Analytics endpoints over HTTP (real routes, schemas, service logic; in-memory storage).

`InMemoryAnalyticsService` is the real `AnalyticsService` with its two
repositories replaced by in-memory equivalents, so `load`, the projections and
the error mapping are exercised unchanged; SQL is covered by the PostgreSQL tests.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from delever_visitors.api.dependencies import get_analytics_service
from delever_visitors.application.analytics import AnalyticsService
from delever_visitors.domain.analytics.scope import CameraEventSummary
from delever_visitors.domain.events import Event
from delever_visitors.domain.queries import event_sort_key
from delever_visitors.domain.runs import AnalysisRun

from .conftest import InMemoryBackend

BASE = "/api/v1/runs/demo1/analytics"


class _NoTransaction:
    @asynccontextmanager
    async def begin(self) -> AsyncIterator[None]:
        yield


class _Runs:
    def __init__(self, backend: InMemoryBackend) -> None:
        self._backend = backend

    async def get(self, run_id: str) -> AnalysisRun | None:
        return self._backend.runs.get(run_id)


class _Events:
    def __init__(self, backend: InMemoryBackend) -> None:
        self._backend = backend

    def _of(self, run_id: str) -> list[Event]:
        return sorted(
            (e for (owner, _), e in self._backend.events.items() if owner == run_id),
            key=event_sort_key,
        )

    async def camera_summaries(self, run_id: str) -> list[CameraEventSummary]:
        by_camera: dict[str, list[int]] = {}
        for event in self._of(run_id):
            by_camera.setdefault(event.camera_id, []).append(event.ts_ms)
        return [
            CameraEventSummary(cam, len(ts), min(ts), max(ts))
            for cam, ts in sorted(by_camera.items())
        ]

    async def list_for_analytics(
        self, run_id: str, *, camera_id: str | None, to_ts_ms: int, limit: int
    ) -> list[Event]:
        selected = [
            e for e in self._of(run_id) if e.ts_ms <= to_ts_ms and camera_id in (None, e.camera_id)
        ]
        return selected[: limit + 1]


class InMemoryAnalyticsService(AnalyticsService):
    def __init__(self, backend: InMemoryBackend) -> None:
        self._session = _NoTransaction()  # type: ignore[assignment]
        self._runs = _Runs(backend)  # type: ignore[assignment]
        self._events = _Events(backend)  # type: ignore[assignment]


@pytest.fixture
def analytics_app(app: FastAPI, backend: InMemoryBackend) -> FastAPI:
    app.dependency_overrides[get_analytics_service] = lambda: InMemoryAnalyticsService(backend)
    return app


@pytest.fixture
def api(analytics_app: FastAPI) -> TestClient:
    return TestClient(analytics_app)


@pytest.fixture
def loaded(api: TestClient, events_payload: list[dict[str, Any]]) -> TestClient:
    assert api.post("/api/v1/runs", json={"run_id": "demo1", "mode": "recorded"}).status_code == 201
    hall = [e for e in events_payload if e["camera_id"] == "hall"]
    assert api.post("/api/v1/runs/demo1/events", json={"events": hall}).status_code == 200
    return api


def get(client: TestClient, path: str, **params: Any) -> Any:
    response = client.get(f"{BASE}/{path}", params=params)
    assert response.status_code == 200, response.text
    return response.json()


# --- Snapshots ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("as_of", "active", "elapsed"),
    [(75_999, 0, None), (76_000, 1, 0), (90_000, 1, 14_000), (119_000, 0, None)],
)
def test_incidents_at_playback_instants(
    loaded: TestClient, as_of: int, active: int, elapsed: int | None
) -> None:
    body = get(loaded, "incidents", as_of_ms=as_of)

    assert body["timeline"]["as_of_ms"] == as_of
    assert body["performance"]["active_incidents"] == active
    if as_of < 76_000:
        assert body["incidents"] == []
    else:
        assert body["incidents"][0]["elapsed_since_open_ms"] == elapsed
        assert body["incidents"][0]["producer_open_duration_ms"] == 60_000


def test_default_instant_is_the_latest_event(loaded: TestClient) -> None:
    body = get(loaded, "overview")

    assert body["timeline"]["as_of_ms"] == 119_000
    assert body["timeline"]["as_of_source"] == "latest_event"
    assert body["run_status"] == "created"
    assert body["available_cameras"] == ["hall"]
    assert body["cleaning"]["alert_to_resolution"]["mean_ms"] == 43_000.0


def test_tables_endpoint(loaded: TestClient) -> None:
    body = get(loaded, "tables", as_of_ms=31_000)
    t04 = next(t for t in body["tables"] if t["table_id"] == "T04")

    assert t04["current_state"] == "dirty"
    assert t04["state_since_ms"] == 31_000
    assert t04["zone"] is None  # no inventory in this run
    assert body["counts"]["dirty"] == 1
    assert body["inventory"]["source"] == "none"


def test_incident_status_filter(loaded: TestClient) -> None:
    resolved = get(loaded, "incidents", status="resolved")
    open_only = get(loaded, "incidents", status="open")

    assert len(resolved["incidents"]) == 1
    assert open_only["incidents"] == []
    assert open_only["status_filter"] == ["open"]


def test_visitors_endpoint_reports_unavailable_metrics(loaded: TestClient) -> None:
    body = get(loaded, "visitors")

    assert body["cameras"] == []
    assert all(m["value"] is None for m in body["unavailable_metrics"])


def test_timeseries_endpoint(loaded: TestClient) -> None:
    body = get(loaded, "timeseries", bucket_ms=30_000, as_of_ms=90_000)

    assert body["bucket_count"] == 3
    assert body["buckets"][-1]["end_ms"] == 90_000
    assert body["buckets"][-1]["active_incidents"] == 1


# --- Cameras ------------------------------------------------------------------------------


def test_multi_camera_timeseries_requires_camera_selection(
    api: TestClient, events_payload: list[dict[str, Any]]
) -> None:
    api.post("/api/v1/runs", json={"run_id": "demo1", "mode": "recorded"})
    api.post("/api/v1/runs/demo1/events", json={"events": events_payload})  # hall + door

    response = api.get(f"{BASE}/timeseries")
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "camera_required"
    assert error["details"] == {"cameras": ["door", "hall"]}

    door = get(api, "timeseries", camera_id="door", bucket_ms=60_000)
    assert sum(b["entries"] for b in door["buckets"]) == 1
    visitors = get(api, "visitors")
    assert [c["camera_id"] for c in visitors["cameras"]] == ["door"]


def test_unknown_camera_returns_an_explained_empty_result(loaded: TestClient) -> None:
    body = get(loaded, "tables", camera_id="nope")

    assert body["tables"] == []
    assert any("nope" in note for note in body["timeline"]["limitations"])


# --- Errors -------------------------------------------------------------------------------


def test_unknown_run_is_404(api: TestClient) -> None:
    response = api.get("/api/v1/runs/missing/analytics/overview")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "run_not_found"


@pytest.mark.parametrize(
    ("path", "params", "code"),
    [
        ("overview", {"as_of_ms": -1}, "validation_error"),
        ("overview", {"as_of_ms": "soon"}, "validation_error"),
        ("tables", {"camera_id": "has space"}, "validation_error"),
        ("incidents", {"status": "closed"}, "validation_error"),
        ("timeseries", {"bucket_ms": 7_000}, "invalid_query"),
    ],
)
def test_invalid_parameters_are_422(
    loaded: TestClient, path: str, params: dict[str, Any], code: str
) -> None:
    response = loaded.get(f"{BASE}/{path}", params=params)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == code


def test_too_many_buckets_is_422(loaded: TestClient) -> None:
    response = loaded.get(f"{BASE}/timeseries", params={"bucket_ms": 5_000, "as_of_ms": 10**9})

    assert response.status_code == 422
    assert "at most" in response.json()["error"]["message"]


def test_without_database_the_endpoints_answer_503(client: TestClient) -> None:
    response = client.get(f"{BASE}/overview")

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "database_not_configured"


def test_openapi_documents_the_analytics_endpoints(client: TestClient) -> None:
    paths = client.get("/openapi.json").json()["paths"]

    for name in ("overview", "tables", "incidents", "visitors", "timeseries"):
        operation = paths[f"/api/v1/runs/{{run_id}}/analytics/{name}"]["get"]
        assert "200" in operation["responses"]
        assert {p["name"] for p in operation["parameters"]} >= {"run_id", "camera_id", "as_of_ms"}


def test_cors_allows_the_frontend_dev_origin(loaded: TestClient) -> None:
    response = loaded.get(f"{BASE}/overview", headers={"Origin": "http://localhost:5173"})

    assert response.headers["access-control-allow-origin"] == "http://localhost:5173"
