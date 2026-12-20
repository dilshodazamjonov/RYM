"""Stage 8B.1 MVP workflow: the employee's "Mark as cleaned" closes the task.

The camera finds the vacated dirty table and raises the alert; the employee confirms
completion. Camera verification after a completion is switched off by default
(`enable_camera_verification`), so a later camera resolution, review_needed or
dismissal never reopens, duplicates or overwrites the completion. Before a completion
the camera's outcomes still end the request (reoccupation, monitoring switched off).

All events are SYNTHETIC fixtures written for these tests. T04 reuses the timing of
Otabek's demo1 sample (dirty 31 s, alert 76 s, camera clear 119 s); the staff presses
at 80 s and 100 s are the scripted demo scenario from the Stage 8B.1 brief.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from delever_visitors.core.settings import Settings
from delever_visitors.domain.actions import (
    ActionRequest,
    IncidentAction,
    InvalidIncidentActionError,
    check_action,
    covering_completion,
    incident_facts,
    incident_state,
)
from delever_visitors.domain.analytics.projection import incidents_response, project
from delever_visitors.domain.analytics.session_board import SessionIncidents, session_board
from delever_visitors.domain.analytics.timeline import resolve_timeline
from delever_visitors.domain.events import Event, parse_event
from delever_visitors.domain.tables import TableState

RUN = "syn_s8b1"
T0 = datetime(2026, 12, 20, 10, 0, tzinfo=UTC)
GRACE = 30_000


def ev(kind: str, ts: int, table: str = "T04", inc: str | None = None, **extra: Any) -> Event:
    data: dict[str, Any] = {
        "event_id": f"syn_{kind}_{table}_{ts}",
        "run_id": RUN,
        "camera_id": "hall",
        "ts_ms": ts,
        "type": kind,
        "source": "table_pipeline",
        "table_id": table,
        **extra,
    }
    if kind != "table_state":
        data["incident_id"] = inc or f"inc_{table}"
        if kind != "review_needed":
            data.setdefault("duration_ms", 1000)
        if kind == "cleaning_resolved":
            data.setdefault("reason", "sustained_clear_verified")
    return parse_event(data)


def state(ts: int, value: str, table: str = "T04", **extra: Any) -> Event:
    return ev("table_state", ts, table, state=value, **extra)


OPEN = [state(2_000, "occupied"), state(31_000, "dirty"), ev("cleaning_opened", 76_000)]
# demo1 T04: the camera later confirms the table clear at 119 s.
DEMO1 = [*OPEN, ev("cleaning_resolved", 119_000), state(119_000, "clear")]


def req(kind: str, ts: int, actor: str = "staff-A", inc: str = "inc_T04") -> ActionRequest:
    return ActionRequest.model_validate(
        {
            "session_id": "s1",
            "camera_id": "hall",
            "action_type": kind,
            "actor_id": actor,
            "recording_ts_ms": ts,
            "idempotency_key": f"{kind}-{ts}-{actor}-{inc}",
        }
    )


def stored(r: ActionRequest, n: int, inc: str = "inc_T04", table: str = "T04") -> IncidentAction:
    return IncidentAction(
        action_id=f"a{n}",
        session_id=r.session_id,
        run_id=RUN,
        camera_id=r.camera_id,
        incident_id=inc,
        table_id=table,
        action_type=r.action_type,
        actor_id=r.actor_id,
        actor_verified=False,
        recording_ts_ms=r.recording_ts_ms,
        idempotency_key=r.idempotency_key,
        note=None,
        created_at=T0 + timedelta(seconds=n),
        verification_grace_ms=GRACE if r.action_type == "staff_completed" else None,
    )


def flow(
    *steps: tuple[str, int], actor: str = "staff-A", inc: str = "inc_T04"
) -> list[IncidentAction]:
    return [stored(req(k, t, actor, inc), n, inc) for n, (k, t) in enumerate(steps)]


CLAIM_AND_DONE = flow(("acknowledge", 80_000), ("staff_completed", 100_000))


def facts_of(events: list[Event], inc: str = "inc_T04") -> Any:
    return incident_facts(RUN, inc, "hall", events, [e for e in events if e.type == "table_state"])


def board(events: list[Event], actions: list[IncidentAction], as_of: int) -> SessionIncidents:
    """The MVP board, exactly as the API builds it (camera verification off by default)."""
    timeline = resolve_timeline(as_of, run_duration_ms=None, latest_event_ms=events[-1].ts_ms)
    projection = project(events, run_id=RUN, timeline=timeline, inventories={})
    states = {
        (t.camera_id, t.table_id): (t.current_state if t.observed else None)
        for t in projection.tables
    }
    return session_board(
        "s1",
        incidents_response(projection, ()),
        actions,
        table_states=states,
        table_histories=projection.table_histories,
        verification_grace_ms=GRACE,
    )


def refused(
    events: list[Event], existing: list[IncidentAction], r: ActionRequest, inc: str = "inc_T04"
) -> str:
    with pytest.raises(InvalidIncidentActionError) as raised:
        check_action(facts_of(events, inc), existing, r)
    return raised.value.reason


def test_camera_verification_is_off_by_default() -> None:
    assert Settings(_env_file=None).enable_camera_verification is False


# --- The demo1 scenario: alert 76 s, claim 80 s, completion 100 s, camera clear 119 s --------


def test_demo1_completion_closes_the_task_with_exact_figures() -> None:
    done = board(DEMO1, CLAIM_AND_DONE, 100_000)
    row = done.incidents[0]
    assert done.camera_verification_enabled is False
    assert (row.staff_status, row.verification.status) == ("completed", "not_required")
    assert row.assignment_active is False
    assert done.active_assignments == []
    assert row.completion is not None
    assert row.completion.completed_at_ms == 100_000
    assert row.completion.actor_id == "staff-A"
    assert row.completion.actor_verified is False
    w = done.workflow
    assert (w.outstanding, w.completed, w.closed_by_camera, w.repeat_alerts) == (0, 1, 0, 0)
    assert w.alert_to_claim.mean_ms == 4_000
    assert w.assignment_to_completion.mean_ms == 20_000
    assert w.alert_to_completion.mean_ms == 24_000
    assert [(a.actor_id, a.completed, a.actor_verified) for a in w.completions_by_actor] == [
        ("staff-A", 1, False)
    ]
    assert w.completions_by_actor[0].alert_to_completion.mean_ms == 24_000
    assert w.camera_verification_enabled is False
    # Nothing waits on the camera in the MVP.
    assert (w.awaiting_verification, w.requiring_review, w.verification_unavailable) == (0, 0, 0)


def test_the_later_camera_resolution_neither_duplicates_nor_overwrites_the_completion() -> None:
    later = board(DEMO1, CLAIM_AND_DONE, 130_000)
    row = later.incidents[0]
    # The raw camera fact is kept on the incident...
    assert (row.incident.status, row.incident.resolved_at_ms) == ("resolved", 119_000)
    # ...but the operational outcome stays the staff completion, counted once.
    assert (row.staff_status, row.verification.status) == ("completed", "not_required")
    assert row.verification.verified_at_ms is None
    w = later.workflow
    assert (w.completed, w.closed_by_camera, w.completions.camera_only) == (1, 0, 0)
    assert w.alert_to_completion.count == 1
    assert w.alert_to_completion.mean_ms == 24_000
    for kind in ("acknowledge", "still_in_use", "staff_completed"):
        assert refused(DEMO1, CLAIM_AND_DONE, req(kind, 125_000, "staff-B")) == "already_completed"


@pytest.mark.parametrize(
    ("as_of", "status", "claimed", "completed"),
    [
        (79_999, "open_unassigned", False, False),
        (80_000, "assigned", True, False),
        (99_999, "assigned", True, False),
        (100_000, "completed", True, True),
        (200_000, "completed", True, True),
    ],
)
def test_rewinding_restores_the_historical_state(
    as_of: int, status: str, claimed: bool, completed: bool
) -> None:
    row = board(DEMO1, CLAIM_AND_DONE, as_of).incidents[0]
    assert row.staff_status == status
    assert (row.assignment is not None, row.completion is not None) == (claimed, completed)
    assert row.hidden_later_actions == sum(a.recording_ts_ms > as_of for a in CLAIM_AND_DONE)
    state_at = incident_state(facts_of(DEMO1), "s1", CLAIM_AND_DONE, as_of)
    assert state_at.staff_status == status


def test_before_the_alert_there_is_no_task() -> None:
    assert board(DEMO1, CLAIM_AND_DONE, 70_000).incidents == []
    assert incident_state(facts_of(DEMO1), "s1", CLAIM_AND_DONE, 70_000).staff_status == "not_open"


# --- Completion without, before or despite camera evidence ------------------------------------


def test_completion_when_no_camera_resolution_ever_arrives() -> None:
    result = board(OPEN, CLAIM_AND_DONE, 600_000)
    row = result.incidents[0]
    assert row.incident.status == "open"  # the camera never closed it; that is kept
    assert (row.staff_status, row.verification.status) == ("completed", "not_required")
    assert (result.workflow.outstanding, result.workflow.completed) == (0, 1)


def test_completion_while_camera_visibility_is_lost() -> None:
    events = [*OPEN, state(90_000, "unknown", reason="camera_dropout")]
    row = board(events, CLAIM_AND_DONE, 300_000).incidents[0]
    assert (row.staff_status, row.verification.status) == ("completed", "not_required")
    assert row.verification.camera_state == "unknown"


@pytest.mark.parametrize(
    "late",
    [
        [ev("review_needed", 140_000, reason="reoccupied_before_clearing")],
        [ev("cleaning_dismissed", 140_000, reason="dirty_monitoring_disabled")],
        [ev("cleaning_resolved", 140_000, reason="table_cleared")],
    ],
    ids=["reoccupied_after", "monitoring_disabled_after", "unconfirmed_after"],
)
def test_camera_outcomes_after_a_completion_never_reopen_it(late: list[Event]) -> None:
    events = [*OPEN, *late]
    row = board(events, CLAIM_AND_DONE, 200_000).incidents[0]
    assert row.incident.active is False  # the camera fact is kept as reported
    assert row.staff_status == "completed"
    w = board(events, CLAIM_AND_DONE, 200_000).workflow
    assert (w.completed, w.requiring_review, w.reoccupied, w.monitoring_disabled) == (1, 0, 0, 0)


# --- Safeguards before a completion are unchanged ------------------------------------------


def test_reoccupation_before_completion_ends_the_assignment_with_a_review() -> None:
    events = [*OPEN, ev("review_needed", 95_000, reason="reoccupied_before_clearing")]
    actions = flow(("acknowledge", 80_000))
    result = board(events, actions, 120_000)
    row = result.incidents[0]
    assert (row.staff_status, row.assignment_active) == ("reoccupied", False)
    assert (result.workflow.requiring_review, result.workflow.completed) == (1, 0)
    assert refused(events, actions, req("staff_completed", 100_000)) == "reoccupied"


def test_monitoring_disabled_before_completion_is_never_a_cleaning() -> None:
    events = [*OPEN, ev("cleaning_dismissed", 95_000, reason="dirty_monitoring_disabled")]
    actions = flow(("acknowledge", 80_000))
    result = board(events, actions, 120_000)
    row = result.incidents[0]
    assert (row.staff_status, row.verification.status) == ("dismissed", "monitoring_disabled")
    assert (result.workflow.monitoring_disabled, result.workflow.completed) == (1, 0)
    assert refused(events, actions, req("staff_completed", 100_000)) == "monitoring_disabled"


def test_camera_clear_before_any_staff_action_closes_without_a_completion() -> None:
    result = board(DEMO1, [], 130_000)
    row = result.incidents[0]
    assert (row.staff_status, row.verification.status) == ("resolved", "camera_only")
    w = result.workflow
    assert (w.completed, w.closed_by_camera, w.outstanding) == (0, 1, 0)
    assert w.alert_to_completion.count == 0
    assert w.alert_to_completion.mean_ms is None


def test_still_in_use_keeps_the_request_open_and_reviewable() -> None:
    actions = flow(("still_in_use", 78_000))
    row = board(OPEN, actions, 90_000).incidents[0]
    assert row.staff_status == "review_requested"
    assert board(OPEN, actions, 90_000).workflow.outstanding == 1
    # Someone can still take it and finish it afterwards.
    check_action(facts_of(OPEN), actions, req("acknowledge", 85_000, "staff-B"))


# --- Two employees ---------------------------------------------------------------------------


def test_conflicting_actions_by_two_employees() -> None:
    claim = flow(("acknowledge", 80_000))
    assert refused(OPEN, claim, req("acknowledge", 81_000, "staff-B")) == "already_claimed"
    assert refused(OPEN, claim, req("staff_completed", 90_000, "staff-B")) == "not_assignee"
    assert refused(OPEN, CLAIM_AND_DONE, req("staff_completed", 101_000)) == "already_completed"
    assert refused(OPEN, [], req("staff_completed", 90_000)) == "not_assigned"


# --- Same dirty episode vs a genuinely new visit ---------------------------------------------

# After the completion at 100 s the camera loses the table, sees it dirty again and the
# pipeline re-raises an alert with a new incident id: the same visit, nobody sat down.
REPEAT = [
    *OPEN,
    state(105_000, "unknown", reason="camera_dropout"),
    state(110_000, "dirty"),
    ev("cleaning_opened", 170_000, inc="inc_T04_b"),
]
# After the completion new guests sit down at 130 s and leave at 200 s: a new request.
NEW_VISIT = [
    *OPEN,
    ev("cleaning_resolved", 119_000),
    state(119_000, "clear"),
    state(130_000, "occupied"),
    state(200_000, "dirty"),
    ev("cleaning_opened", 260_000, inc="inc_T04_b"),
]


def test_the_same_dirty_episode_does_not_reopen_after_a_completion() -> None:
    result = board(REPEAT, CLAIM_AND_DONE, 200_000)
    rows = {r.incident.incident_id: r for r in result.incidents}
    repeat = rows["inc_T04_b"]
    assert repeat.staff_status == "repeat_alert"
    assert repeat.repeat_of is not None
    assert (repeat.repeat_of.incident_id, repeat.repeat_of.completed_at_ms) == ("inc_T04", 100_000)
    assert rows["inc_T04"].staff_status == "completed"
    w = result.workflow
    assert (w.outstanding, w.completed, w.repeat_alerts, w.alerts_opened) == (0, 1, 1, 1)
    for kind in ("acknowledge", "still_in_use"):
        with pytest.raises(InvalidIncidentActionError) as raised:
            check_action(
                facts_of(REPEAT, "inc_T04_b"),
                [],
                req(kind, 175_000, "staff-B", "inc_T04_b"),
                repeat_of=repeat.repeat_of,
            )
        assert raised.value.reason == "repeat_alert"


def test_a_new_occupancy_and_departure_makes_a_new_request() -> None:
    result = board(NEW_VISIT, CLAIM_AND_DONE, 270_000)
    rows = {r.incident.incident_id: r for r in result.incidents}
    assert rows["inc_T04_b"].staff_status == "open_unassigned"
    assert rows["inc_T04_b"].repeat_of is None
    assert (result.workflow.outstanding, result.workflow.completed) == (1, 1)

    second = [
        *CLAIM_AND_DONE,
        stored(req("acknowledge", 265_000, "staff-B", "inc_T04_b"), 10, "inc_T04_b"),
        stored(req("staff_completed", 290_000, "staff-B", "inc_T04_b"), 11, "inc_T04_b"),
    ]
    w = board(NEW_VISIT, second, 300_000).workflow
    assert (w.outstanding, w.completed) == (0, 2)
    assert w.alert_to_claim.mean_ms == (4_000 + 5_000) / 2
    assert w.alert_to_completion.mean_ms == (24_000 + 30_000) / 2
    assert sorted((a.actor_id, a.completed) for a in w.completions_by_actor) == [
        ("staff-A", 1),
        ("staff-B", 1),
    ]


def test_occupancy_overlapping_the_completion_is_a_new_visit() -> None:
    # Guests sat down before the employee pressed the button and left afterwards.
    history = [
        (31_000, TableState.DIRTY),
        (95_000, TableState.OCCUPIED),
        (150_000, TableState.DIRTY),
    ]
    done = CLAIM_AND_DONE[1]
    assert covering_completion(200_000, [done], history) is None
    still_dirty = [
        (31_000, TableState.DIRTY),
        (105_000, TableState.UNKNOWN),
        (110_000, TableState.DIRTY),
    ]
    assert covering_completion(200_000, [done], still_dirty) is not None
    # A completion after the alert opened cannot cover it.
    assert covering_completion(90_000, [done], still_dirty) is None


def test_missing_measurements_stay_unavailable() -> None:
    w = board(OPEN, [], 200_000).workflow
    assert w.outstanding == 1
    for stats in (w.alert_to_claim, w.assignment_to_completion, w.alert_to_completion):
        assert (stats.count, stats.mean_ms, stats.median_ms) == (0, None, None)
    assert w.completions_by_actor == []
