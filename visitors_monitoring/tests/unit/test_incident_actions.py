"""Pure rules for staff actions on cleaning incidents (domain.actions, session_board)."""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from pydantic import ValidationError

from delever_visitors.domain.actions import (
    ActionRequest,
    IncidentAction,
    IncidentCameraMismatchError,
    IncidentNotFoundError,
    InvalidIncidentActionError,
    check_action,
    incident_facts,
    incident_state,
    request_fingerprint,
)
from delever_visitors.domain.analytics.projection import incidents_response, project
from delever_visitors.domain.analytics.session_board import session_board
from delever_visitors.domain.analytics.timeline import resolve_timeline
from delever_visitors.domain.events import Event, parse_event

RUN, INC = "demo1", "inc_T04"
T0 = datetime(2026, 12, 19, 10, 0, tzinfo=UTC)


def cleaning(kind: str, ts: int, camera: str = "hall", **extra: Any) -> Event:
    data: dict[str, Any] = {
        "event_id": f"{kind}_{ts}_{camera}",
        "run_id": RUN,
        "camera_id": camera,
        "ts_ms": ts,
        "type": kind,
        "source": "table_pipeline",
        "table_id": "T04",
        "incident_id": INC,
        **extra,
    }
    if kind != "review_needed":
        data.setdefault("duration_ms", 1000)
    if kind == "cleaning_resolved":
        data.setdefault("reason", "sustained_clear_verified")
    return parse_event(data)


EVENTS = [cleaning("cleaning_opened", 76_000), cleaning("cleaning_resolved", 119_000)]


def request(kind: str = "acknowledge", ts: int = 80_000, **changes: Any) -> ActionRequest:
    data: dict[str, Any] = {
        "session_id": "s1",
        "camera_id": "hall",
        "action_type": kind,
        "actor_id": "staff-A",
        "recording_ts_ms": ts,
        "idempotency_key": f"k-{kind}-{ts}",
        **changes,
    }
    return ActionRequest.model_validate(data)


def stored(req: ActionRequest, n: int = 0) -> IncidentAction:
    return IncidentAction(
        action_id=f"a{n}",
        session_id=req.session_id,
        run_id=RUN,
        camera_id=req.camera_id,
        incident_id=INC,
        table_id="T04",
        action_type=req.action_type,
        actor_id=req.actor_id,
        actor_verified=False,
        recording_ts_ms=req.recording_ts_ms,
        idempotency_key=req.idempotency_key,
        note=req.note,
        created_at=T0 + timedelta(seconds=n),
    )


def facts(events: list[Event] = EVENTS, camera: str = "hall") -> Any:
    return incident_facts(RUN, INC, camera, events)


# --- Validation ------------------------------------------------------------------------------


def test_table_is_derived_from_the_incident() -> None:
    assert facts().table_id == "T04"


def test_unknown_incident_and_foreign_camera() -> None:
    with pytest.raises(IncidentNotFoundError):
        incident_facts(RUN, "nope", "hall", EVENTS)
    with pytest.raises(IncidentCameraMismatchError) as caught:
        incident_facts(RUN, INC, "patio", EVENTS)
    assert caught.value.cameras == ("hall",)


@pytest.mark.parametrize(
    ("ts", "reason"),
    [(75_999, "not_open"), (119_000, "already_resolved"), (130_000, "already_resolved")],
)
def test_actions_only_while_the_request_is_open(ts: int, reason: str) -> None:
    with pytest.raises(InvalidIncidentActionError) as caught:
        check_action(facts(), [], request(ts=ts))
    assert caught.value.reason == reason


def test_action_exactly_at_opening_and_just_before_resolution() -> None:
    check_action(facts(), [], request(ts=76_000))
    check_action(facts(), [], request(ts=118_999))


def test_resolution_without_opening_rejects_actions() -> None:
    with pytest.raises(InvalidIncidentActionError) as caught:
        check_action(facts([cleaning("cleaning_resolved", 119_000)]), [], request(ts=90_000))
    assert caught.value.reason == "not_open"


def test_second_claim_is_rejected_whoever_sends_it() -> None:
    first = stored(request())
    for actor in ("staff-A", "staff-B"):
        with pytest.raises(InvalidIncidentActionError) as caught:
            check_action(facts(), [first], request(ts=85_000, actor_id=actor, idempotency_key="x"))
        assert caught.value.reason == "already_claimed"
        assert caught.value.details["actor_id"] == "staff-A"


def test_review_once_and_claim_then_review_allowed() -> None:
    claim = stored(request())
    check_action(facts(), [claim], request("still_in_use", 85_000))
    review = stored(request("still_in_use", 85_000), 1)
    with pytest.raises(InvalidIncidentActionError) as caught:
        check_action(facts(), [claim, review], request("still_in_use", 86_000, idempotency_key="y"))
    assert caught.value.reason == "review_already_requested"


def test_action_before_a_later_recorded_action_is_out_of_order() -> None:
    review = stored(request("still_in_use", 85_000))
    with pytest.raises(InvalidIncidentActionError) as caught:
        check_action(facts(), [review], request("acknowledge", 80_000))
    assert caught.value.reason == "out_of_order"


def test_fingerprint_covers_payload_and_scope() -> None:
    base = request_fingerprint(RUN, INC, request())
    assert base == request_fingerprint(RUN, INC, request())
    assert base != request_fingerprint(RUN, INC, request(actor_id="staff-B"))
    assert base != request_fingerprint(RUN, "other", request())
    assert base != request_fingerprint("run2", INC, request())


@pytest.mark.parametrize(
    "changes",
    [
        {"action_type": "resolve"},
        {"actor_id": ""},
        {"recording_ts_ms": -1},
        {"recording_ts_ms": 1.5},
        {"session_id": "has space"},
        {"idempotency_key": ""},
        {"table_id": "T09"},
    ],
)
def test_malformed_requests(changes: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        request(**changes)


# --- State at a replay instant --------------------------------------------------------------


def test_state_timeline_claim_rewind_and_resolution() -> None:
    claim = stored(request())
    at_79 = incident_state(facts(), "s1", [claim], 79_000)
    at_90 = incident_state(facts(), "s1", [claim], 90_000)
    at_119 = incident_state(facts(), "s1", [claim], 119_000)
    before = incident_state(facts(), "s1", [claim], 75_999)

    assert (before.staff_status, before.opened_at_ms) == ("not_open", None)
    assert (at_79.staff_status, at_79.assignment, at_79.hidden_later_actions) == (
        "open_unassigned",
        None,
        1,
    )
    assert at_90.staff_status == "assigned"
    assert at_90.assignment is not None
    assert (at_90.assignment.actor_id, at_90.elapsed_since_open_ms) == ("staff-A", 14_000)
    assert at_90.assignment.actor_verified is False
    assert (at_119.staff_status, at_119.resolved_at_ms, at_119.elapsed_since_open_ms) == (
        "resolved",
        119_000,
        None,
    )
    assert [a.action_id for a in at_119.history] == ["a0"]  # audit kept after resolution


def test_review_states() -> None:
    review = stored(request("still_in_use", 85_000))
    state = incident_state(facts(), "s1", [review], 90_000)
    producer = incident_state(facts([*EVENTS, cleaning("review_needed", 88_000)]), "s1", [], 90_000)

    assert state.staff_status == "review_requested"
    assert state.staff_review is not None
    assert state.staff_review.requested_at_ms == 85_000
    # Stage 8B: the pipeline's review_needed ends the incident ("guests sat down first").
    assert producer.staff_status == "reoccupied"
    assert producer.producer_review_at_ms == 88_000
    assert producer.assignment_active is False
    assert producer.verification.status == "reoccupied"
    assert producer.elapsed_since_open_ms is None


def test_board_overlays_actions_without_changing_incidents() -> None:
    events = [
        parse_event(
            {
                "event_id": "t1",
                "run_id": RUN,
                "camera_id": "hall",
                "ts_ms": 31_000,
                "type": "table_state",
                "source": "table_pipeline",
                "table_id": "T04",
                "state": "dirty",
            }
        ),
        *EVENTS,
    ]
    claim = stored(request())
    for as_of, status, hidden in [(79_000, "open_unassigned", 1), (90_000, "assigned", 0)]:
        timeline = resolve_timeline(as_of, run_duration_ms=None, latest_event_ms=119_000)
        incidents = incidents_response(
            project(events, run_id=RUN, timeline=timeline, inventories={})
        )
        board = session_board("s1", incidents, [claim])
        row = board.incidents[0]
        assert (row.staff_status, row.hidden_later_actions) == (status, hidden)
        assert row.incident == incidents.incidents[0]  # the 5B.1 projection, unchanged
