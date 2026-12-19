"""Event ingestion and retrieval over HTTP."""

from typing import Any

import pytest
from fastapi.testclient import TestClient

from delever_visitors.api.schemas import MAX_INGEST_BATCH_SIZE

EVENTS_URL = "/api/v1/runs/demo1/events"


def sort_key(event: dict[str, Any]) -> tuple[int, str]:
    return (event["ts_ms"], event["event_id"])


def ingest(client: TestClient, events: list[dict[str, Any]], url: str = EVENTS_URL) -> Any:
    return client.post(url, json={"events": events})


def all_event_ids(client: TestClient, **params: Any) -> list[str]:
    response = client.get(EVENTS_URL, params={"limit": 1000, **params})
    assert response.status_code == 200, response.text
    return [event["event_id"] for event in response.json()["items"]]


# --- Ingestion ------------------------------------------------------------------------------


def test_first_ingestion_inserts_everything(
    client: TestClient, demo_run: dict[str, Any], events_payload: list[dict[str, Any]]
) -> None:
    response = ingest(client, events_payload)

    assert response.status_code == 200
    assert response.json() == {"run_id": "demo1", "received": 7, "inserted": 7, "duplicates": 0}


def test_repeated_ingestion_is_idempotent(
    client: TestClient, demo_run: dict[str, Any], events_payload: list[dict[str, Any]]
) -> None:
    ingest(client, events_payload)

    response = ingest(client, events_payload)

    assert response.status_code == 200
    assert response.json() == {"run_id": "demo1", "received": 7, "inserted": 0, "duplicates": 7}
    assert len(all_event_ids(client)) == 7


def test_partial_overlap_inserts_only_new_events(
    client: TestClient, demo_run: dict[str, Any], events_payload: list[dict[str, Any]]
) -> None:
    ingest(client, events_payload[:4])

    response = ingest(client, events_payload[2:])

    assert response.json() == {"run_id": "demo1", "received": 5, "inserted": 3, "duplicates": 2}


def test_conflicting_duplicate_rejects_the_whole_batch(
    client: TestClient, demo_run: dict[str, Any], events_payload: list[dict[str, Any]]
) -> None:
    ingest(client, events_payload[:3])
    changed = {**events_payload[0], "confidence": 0.5}
    new_event = events_payload[3]

    response = ingest(client, [new_event, changed])

    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "event_conflict"
    assert error["details"] == {"scope": "stored", "event_ids": [changed["event_id"]]}
    # Nothing from the rejected batch was stored.
    assert new_event["event_id"] not in all_event_ids(client)


def test_conflict_inside_one_batch(
    client: TestClient, demo_run: dict[str, Any], events_payload: list[dict[str, Any]]
) -> None:
    changed = {**events_payload[0], "reason": "different"}

    response = ingest(client, [events_payload[0], changed])

    assert response.status_code == 409
    assert response.json()["error"]["details"]["scope"] == "batch"


def test_events_must_belong_to_the_path_run(
    client: TestClient, events_payload: list[dict[str, Any]]
) -> None:
    client.post("/api/v1/runs", json={"run_id": "other", "mode": "recorded"})

    response = ingest(client, events_payload, url="/api/v1/runs/other/events")

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "event_run_mismatch"
    assert len(error["details"]["event_ids"]) == 7


def test_ingestion_into_missing_run(
    client: TestClient, events_payload: list[dict[str, Any]]
) -> None:
    response = ingest(client, events_payload)

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "run_not_found"


def test_terminal_run_rejects_events(
    client: TestClient, demo_run: dict[str, Any], events_payload: list[dict[str, Any]]
) -> None:
    client.patch("/api/v1/runs/demo1", json={"status": "completed"})

    response = ingest(client, events_payload)

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "run_not_writable"


@pytest.mark.parametrize(
    "mutation",
    [
        {"ts_ms": 2000.5},
        {"ts_ms": "2000"},
        {"ts_ms": -1},
        {"confidence": 1.5},
        {"type": "walkout"},
        {"state": "unoccupied_dirty"},
        {"unexpected": "field"},
        {"source": "visitor_pipeline"},
    ],
)
def test_invalid_events_are_rejected(
    client: TestClient,
    demo_run: dict[str, Any],
    events_payload: list[dict[str, Any]],
    mutation: dict[str, Any],
) -> None:
    response = ingest(client, [{**events_payload[0], **mutation}])

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"
    assert all_event_ids(client) == []


def test_empty_and_oversized_batches_are_rejected(
    client: TestClient, demo_run: dict[str, Any], events_payload: list[dict[str, Any]]
) -> None:
    template = events_payload[0]
    oversized = [
        {**template, "event_id": f"t_{index}"} for index in range(MAX_INGEST_BATCH_SIZE + 1)
    ]

    assert ingest(client, []).status_code == 422
    assert ingest(client, oversized).status_code == 422


def test_producer_durations_and_timestamps_are_stored_unchanged(
    client: TestClient, demo_run: dict[str, Any], events_payload: list[dict[str, Any]]
) -> None:
    ingest(client, events_payload)

    response = client.get(EVENTS_URL, params={"type": "cleaning_opened"})
    opened = response.json()["items"][0]

    assert opened["ts_ms"] == 76_000
    # The producer's 60 s already includes time credited before the dirty
    # classification at 31 s; it is not recomputed as 76 000 - 31 000.
    assert opened["duration_ms"] == 60_000
    assert opened["event_id"] == "c_T04_76000_dddddddddd"


# --- Retrieval ------------------------------------------------------------------------------


def test_events_round_trip_in_chronological_order(
    client: TestClient, demo_run: dict[str, Any], events_payload: list[dict[str, Any]]
) -> None:
    ingest(client, list(reversed(events_payload)))

    response = client.get(EVENTS_URL)

    assert response.status_code == 200
    body = response.json()
    assert body["items"] == sorted(events_payload, key=sort_key)
    assert "next_cursor" not in body


@pytest.mark.parametrize(
    ("params", "expected"),
    [
        ({"camera_id": "door"}, ["v_P03_76000_ffffffffff"]),
        (
            {"type": ["cleaning_opened", "cleaning_resolved"]},
            ["c_T04_76000_dddddddddd", "c_T04_119000_gggggggggg"],
        ),
        ({"track_id": "P03"}, ["v_P03_76000_ffffffffff"]),
        ({"table_id": "T01"}, ["t_T01_2000_aaaaaaaaaa"]),
        (
            {"incident_id": "inc_T04_76000_eeeeeeee"},
            ["c_T04_76000_dddddddddd", "c_T04_119000_gggggggggg"],
        ),
        (
            {"from_ts_ms": 31_000, "to_ts_ms": 76_000},
            ["t_T04_31000_cccccccccc", "c_T04_76000_dddddddddd", "v_P03_76000_ffffffffff"],
        ),
    ],
)
def test_filters(
    client: TestClient,
    demo_run: dict[str, Any],
    events_payload: list[dict[str, Any]],
    params: dict[str, Any],
    expected: list[str],
) -> None:
    ingest(client, events_payload)

    assert all_event_ids(client, **params) == expected


def test_playback_position_returns_events_through_the_playhead(
    client: TestClient, demo_run: dict[str, Any], events_payload: list[dict[str, Any]]
) -> None:
    ingest(client, events_payload)

    ids = all_event_ids(client, to_ts_ms=76_000)

    assert len(ids) == 5
    assert ids[-2:] == ["c_T04_76000_dddddddddd", "v_P03_76000_ffffffffff"]


@pytest.mark.parametrize("limit", [1, 2, 3])
def test_pagination_with_equal_timestamps(
    client: TestClient,
    demo_run: dict[str, Any],
    events_payload: list[dict[str, Any]],
    limit: int,
) -> None:
    ingest(client, events_payload)
    collected: list[str] = []
    params: dict[str, Any] = {"limit": limit}

    for _ in range(len(events_payload) + 1):
        body = client.get(EVENTS_URL, params=params).json()
        collected.extend(event["event_id"] for event in body["items"])
        if "next_cursor" not in body:
            break
        params = {"limit": limit, "cursor": body["next_cursor"]}

    assert collected == [event["event_id"] for event in sorted(events_payload, key=sort_key)]


@pytest.mark.parametrize(
    ("params", "code"),
    [
        ({"from_ts_ms": 5000, "to_ts_ms": 4000}, "invalid_query"),
        ({"type": "walkout"}, "invalid_query"),
        ({"cursor": "ev1.garbage"}, "invalid_cursor"),
        ({"limit": 0}, "validation_error"),
        ({"limit": 1001}, "validation_error"),
        ({"from_ts_ms": -1}, "validation_error"),
        ({"camera_id": "two words"}, "validation_error"),
    ],
)
def test_invalid_event_queries(
    client: TestClient, demo_run: dict[str, Any], params: dict[str, Any], code: str
) -> None:
    response = client.get(EVENTS_URL, params=params)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == code


def test_listing_events_of_missing_run(client: TestClient) -> None:
    response = client.get("/api/v1/runs/nope/events")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "run_not_found"
