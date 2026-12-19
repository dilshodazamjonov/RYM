"""Run registration, retrieval, listing and lifecycle updates over HTTP."""

from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient


def create(client: TestClient, run_id: str, **fields: Any) -> dict[str, Any]:
    response = client.post("/api/v1/runs", json={"run_id": run_id, "mode": "recorded", **fields})
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


# --- Create and get -----------------------------------------------------------------------


def test_create_run(client: TestClient) -> None:
    body = create(client, "demo1", metadata={"source": "sample.mp4"})

    assert body["run_id"] == "demo1"
    assert body["mode"] == "recorded"
    assert body["status"] == "created"
    assert body["started_at_utc"] is None
    assert body["duration_ms"] is None
    assert body["metadata"] == {"source": "sample.mp4"}
    assert datetime.fromisoformat(body["created_at"]).tzinfo is not None


def test_start_time_is_returned_in_utc(client: TestClient) -> None:
    body = create(client, "live1", mode="live", started_at_utc="2026-12-19T12:00:00+05:00")

    assert datetime.fromisoformat(body["started_at_utc"]) == datetime(2026, 12, 19, 7, tzinfo=UTC)
    assert body["mode"] == "live"


def test_get_run(client: TestClient, demo_run: dict[str, Any]) -> None:
    response = client.get("/api/v1/runs/demo1")

    assert response.status_code == 200
    assert response.json() == demo_run


def test_missing_run(client: TestClient) -> None:
    response = client.get("/api/v1/runs/nope")

    assert response.status_code == 404
    error = response.json()["error"]
    assert error["code"] == "run_not_found"
    assert "nope" in error["message"]


def test_duplicate_run_id_is_a_conflict(client: TestClient, demo_run: dict[str, Any]) -> None:
    response = client.post("/api/v1/runs", json={"run_id": "demo1", "mode": "live"})

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "run_already_exists"


@pytest.mark.parametrize(
    "payload",
    [
        {"run_id": "demo1"},
        {"run_id": "demo1", "mode": "replay"},
        {"run_id": "has space", "mode": "recorded"},
        {"run_id": "", "mode": "recorded"},
        {"run_id": "demo1", "mode": "recorded", "started_at_utc": "2026-12-19T12:00:00"},
        {"run_id": "demo1", "mode": "recorded", "duration_ms": -1},
        {"run_id": "demo1", "mode": "recorded", "duration_ms": 1.5},
        {"run_id": "demo1", "mode": "recorded", "metadata": {"x": "y" * 20_000}},
        {"run_id": "demo1", "mode": "recorded", "status": "running"},
    ],
)
def test_invalid_run_requests(client: TestClient, payload: dict[str, Any]) -> None:
    response = client.post("/api/v1/runs", json=payload)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


# --- List ---------------------------------------------------------------------------------


def test_list_runs_newest_first_with_pagination(client: TestClient) -> None:
    for run_id in ("run_a", "run_b", "run_c"):
        create(client, run_id)

    first = client.get("/api/v1/runs", params={"limit": 2}).json()
    assert [run["run_id"] for run in first["items"]] == ["run_c", "run_b"]
    assert first["next_cursor"]

    second = client.get("/api/v1/runs", params={"limit": 2, "cursor": first["next_cursor"]})
    assert [run["run_id"] for run in second.json()["items"]] == ["run_a"]
    assert second.json()["next_cursor"] is None


def test_list_runs_filters_by_status(client: TestClient) -> None:
    create(client, "run_a")
    create(client, "run_b")
    client.patch("/api/v1/runs/run_b", json={"status": "running"})

    body = client.get("/api/v1/runs", params={"status": "running"}).json()

    assert [run["run_id"] for run in body["items"]] == ["run_b"]


@pytest.mark.parametrize(
    "params",
    [{"limit": 0}, {"limit": 201}, {"status": "paused"}, {"cursor": "garbage"}],
)
def test_invalid_list_parameters(client: TestClient, params: dict[str, Any]) -> None:
    response = client.get("/api/v1/runs", params=params)

    assert response.status_code == 422
    assert response.json()["error"]["code"] in {"validation_error", "invalid_cursor"}


# --- Lifecycle ------------------------------------------------------------------------------


def test_run_lifecycle(client: TestClient, demo_run: dict[str, Any]) -> None:
    running = client.patch(
        "/api/v1/runs/demo1",
        json={"status": "running", "started_at_utc": "2026-12-19T09:00:00Z"},
    )
    assert running.status_code == 200
    assert running.json()["status"] == "running"

    completed = client.patch(
        "/api/v1/runs/demo1", json={"status": "completed", "duration_ms": 120_000}
    )
    assert completed.status_code == 200
    assert completed.json()["status"] == "completed"
    assert completed.json()["duration_ms"] == 120_000
    assert completed.json()["mode"] == "recorded"


def test_invalid_transition(client: TestClient, demo_run: dict[str, Any]) -> None:
    client.patch("/api/v1/runs/demo1", json={"status": "completed"})

    response = client.patch("/api/v1/runs/demo1", json={"status": "running"})

    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "invalid_run_transition"
    assert error["details"] == {"current": "completed", "requested": "running"}


def test_repeating_a_terminal_status_is_idempotent(
    client: TestClient, demo_run: dict[str, Any]
) -> None:
    first = client.patch("/api/v1/runs/demo1", json={"status": "cancelled"})
    again = client.patch("/api/v1/runs/demo1", json={"status": "cancelled"})

    assert again.status_code == 200
    assert again.json() == first.json()


def test_terminal_run_fields_are_frozen(client: TestClient, demo_run: dict[str, Any]) -> None:
    client.patch("/api/v1/runs/demo1", json={"status": "completed", "duration_ms": 1000})

    response = client.patch("/api/v1/runs/demo1", json={"duration_ms": 2000})

    assert response.status_code == 409


def test_update_missing_run(client: TestClient) -> None:
    response = client.patch("/api/v1/runs/nope", json={"status": "running"})

    assert response.status_code == 404


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"status": None},
        {"status": "paused"},
        {"mode": "live"},
        {"metadata": {}},
        {"started_at_utc": "2026-12-19T09:00:00"},
    ],
)
def test_invalid_updates(
    client: TestClient, demo_run: dict[str, Any], payload: dict[str, Any]
) -> None:
    response = client.patch("/api/v1/runs/demo1", json=payload)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"
