"""Stage 7 cleaning workflow: staff completion vs camera verification (pure rules).

All events below are SYNTHETIC regression fixtures written for these tests. They
reuse the T04 timing of Otabek's sample (dirty 31 s, alert 76 s, camera clear 119 s)
where that is the point of the test, and are labelled `syn_*` otherwise.

Stage 8B.1: these are the camera-verification rules, so every call here switches
`camera_verification` on. The MVP default (the employee's completion closes the task)
is tested in test_stage8b1_mvp.py.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from delever_visitors.domain.actions import (
    ActionRequest,
    IncidentAction,
    InvalidIncidentActionError,
    check_action,
    completion_of,
    incident_facts,
    incident_state,
)
from delever_visitors.domain.analytics.projection import incidents_response, project
from delever_visitors.domain.analytics.session_board import session_board
from delever_visitors.domain.analytics.timeline import resolve_timeline
from delever_visitors.domain.cleaning_workflow import (
    StaffCompletion,
    camera_state_at,
    verification_state,
)
from delever_visitors.domain.events import Event, parse_event

RUN = "syn_stage7"
T0 = datetime(2026, 12, 19, 10, 0, tzinfo=UTC)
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
            # The producer's clearance rule; only this reason is a camera confirmation.
            data.setdefault("reason", "sustained_clear_verified")
    return parse_event(data)


def state(ts: int, value: str, table: str = "T04") -> Event:
    return ev("table_state", ts, table, state=value)


# T04 as in the sample: occupied 2 s, dirty 31 s, alert 76 s, camera clear 119 s.
T04 = [
    state(2_000, "occupied"),
    state(31_000, "dirty"),
    ev("cleaning_opened", 76_000),
    ev("cleaning_resolved", 119_000),
    state(119_000, "clear"),
]


def req(kind: str, ts: int, actor: str = "staff-A", **kw: Any) -> ActionRequest:
    data: dict[str, Any] = {
        "session_id": "s1",
        "camera_id": "hall",
        "action_type": kind,
        "actor_id": actor,
        "recording_ts_ms": ts,
        "idempotency_key": f"{kind}-{ts}-{actor}",
        **kw,
    }
    return ActionRequest.model_validate(data)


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
        note=r.note,
        created_at=T0 + timedelta(seconds=n),
        verification_grace_ms=GRACE if r.action_type == "staff_completed" else None,
    )


def facts_of(events: list[Event], inc: str = "inc_T04") -> Any:
    tables = [e for e in events if e.type == "table_state"]
    return incident_facts(RUN, inc, "hall", events, tables)


# --- verification_state ------------------------------------------------------------------


def completion(at: int, grace: int = GRACE) -> StaffCompletion:
    return StaffCompletion(
        action_id="c",
        actor_id="staff-A",
        actor_verified=False,
        completed_at_ms=at,
        verification_grace_ms=grace,
        verification_due_at_ms=at + grace,
    )


@pytest.mark.parametrize(
    ("done", "resolved", "camera", "as_of", "status", "review_since"),
    [
        (None, None, "dirty", 90_000, "not_completed", None),
        (None, 119_000, "clear", 119_000, "camera_only", None),
        (85_000, None, "dirty", 114_999, "pending", None),
        (85_000, None, "dirty", 115_000, "review_required", 115_000),
        (85_000, None, "occupied", 200_000, "review_required", 115_000),
        (85_000, None, "clear", 200_000, "pending", None),
        (85_000, 100_000, "clear", 100_000, "verified", None),
        (85_000, 119_000, "clear", 119_000, "verified", 115_000),
        (85_000, None, "unknown", 200_000, "unavailable", None),
        (85_000, None, None, 90_000, "unavailable", None),
    ],
)
def test_verification_matrix(
    done: int | None,
    resolved: int | None,
    camera: Any,
    as_of: int,
    status: str,
    review_since: int | None,
) -> None:
    v = verification_state(
        completion(done) if done else None, resolved, camera, as_of, camera_verification=True
    )

    assert v.status == status
    assert v.review_since_ms == review_since
    if status == "verified":
        assert done is not None
        assert resolved is not None
        assert v.completion_to_verification_ms == resolved - done


def test_camera_state_at_is_inclusive_and_ordered() -> None:
    states = [(2_000, "occupied"), (31_000, "dirty"), (119_000, "clear")]

    assert camera_state_at(states, 1_999) is None  # type: ignore[arg-type]
    assert camera_state_at(states, 31_000) == "dirty"  # type: ignore[arg-type]
    assert camera_state_at(states, 500_000) == "clear"  # type: ignore[arg-type]


# --- check_action ------------------------------------------------------------------------


def refused(existing: list[IncidentAction], r: ActionRequest, events: list[Event] = T04) -> str:
    with pytest.raises(InvalidIncidentActionError) as err:
        check_action(facts_of(events), existing, r, camera_verification=True)
    return err.value.reason


def test_completion_needs_a_visible_claim_by_the_same_actor() -> None:
    claim = stored(req("acknowledge", 80_000), 0)

    assert refused([], req("staff_completed", 85_000)) == "not_assigned"
    assert refused([claim], req("staff_completed", 79_000)) == "not_assigned"
    assert refused([claim], req("staff_completed", 85_000, actor="staff-B")) == "not_assignee"
    # allowed:
    check_action(facts_of(T04), [claim], req("staff_completed", 85_000), camera_verification=True)


def test_completion_is_once_and_blocks_a_later_review() -> None:
    done = [stored(req("acknowledge", 80_000), 0), stored(req("staff_completed", 85_000), 1)]

    assert refused(done, req("staff_completed", 90_000)) == "already_completed"
    assert refused(done, req("still_in_use", 90_000, actor="staff-B")) == "already_completed"
    assert refused(done, req("acknowledge", 90_000, actor="staff-B")) == "already_claimed"


def test_camera_resolution_before_completion_is_refused_gracefully() -> None:
    claim = stored(req("acknowledge", 80_000), 0)

    assert refused([claim], req("staff_completed", 119_000)) == "already_resolved"
    assert refused([], req("staff_completed", 60_000)) == "not_open"


def test_completion_after_still_in_use_is_allowed() -> None:
    existing = [
        stored(req("acknowledge", 80_000), 0),
        stored(req("still_in_use", 82_000, actor="staff-B"), 1),
    ]
    check_action(facts_of(T04), existing, req("staff_completed", 90_000), camera_verification=True)


# --- incident_state over the replay timeline ----------------------------------------------


def test_full_flow_with_review_then_late_camera_verification() -> None:
    actions = [stored(req("acknowledge", 80_000), 0), stored(req("staff_completed", 85_000), 1)]
    f = facts_of(T04)

    def at(t: int) -> Any:
        return incident_state(f, "s1", actions, t, camera_verification=True)

    assert at(79_000).staff_status == "open_unassigned"
    assert at(79_000).hidden_later_actions == 2
    assert (at(84_000).staff_status, at(84_000).assignment_active) == ("assigned", True)
    done = at(85_000)
    assert (done.staff_status, done.assignment_active) == ("staff_completed", False)
    assert done.completion is not None
    assert done.completion.verification_due_at_ms == 115_000
    assert done.verification.status == "pending"
    review = at(115_000)
    assert review.staff_status == "verification_review"
    assert review.verification.camera_state == "dirty"
    final = at(119_000)
    assert final.staff_status == "resolved"
    assert final.verification.status == "verified"
    assert final.verification.review_since_ms == 115_000
    assert final.verification.completion_to_verification_ms == 34_000
    # Rewind: the completion is hidden, never deleted.
    rewound = at(82_000)
    assert (rewound.staff_status, rewound.hidden_later_actions) == ("assigned", 1)
    assert rewound.completion is None


def test_completion_within_grace_is_verified_without_review() -> None:
    actions = [stored(req("acknowledge", 80_000), 0), stored(req("staff_completed", 95_000), 1)]

    final = incident_state(facts_of(T04), "s1", actions, 119_000, camera_verification=True)

    assert final.verification.status == "verified"
    assert final.verification.review_since_ms is None


def test_unavailable_camera_keeps_the_manual_completion_and_raises_no_review() -> None:
    # SYNTHETIC: T09 loses its camera view at 88 s and never gets it back.
    events = [
        state(10_000, "dirty", "T09"),
        ev("cleaning_opened", 40_000, "T09"),
        state(88_000, "unknown", "T09"),
    ]
    actions = [
        stored(req("acknowledge", 50_000), 0, "inc_T09", "T09"),
        stored(req("staff_completed", 90_000), 1, "inc_T09", "T09"),
    ]
    f = facts_of(events, "inc_T09")

    later = incident_state(f, "s1", actions, 300_000, camera_verification=True)

    assert later.staff_status == "staff_completed"
    assert later.verification.status == "unavailable"
    assert later.completion is not None
    assert later.completion.actor_id == "staff-A"


def test_completion_keeps_the_grace_stored_with_it() -> None:
    action = stored(req("staff_completed", 85_000), 1).model_copy(
        update={"verification_grace_ms": 5_000}
    )

    c = completion_of(action)

    assert c is not None
    assert c.verification_due_at_ms == 90_000
    assert completion_of(stored(req("acknowledge", 80_000), 0)) is None


# --- Staff board and manager summary ------------------------------------------------------


def board(events: list[Event], actions: list[IncidentAction], as_of: int, **kw: Any) -> Any:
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
        verification_grace_ms=GRACE,
        **{"camera_verification": True, **kw},
    )


# SYNTHETIC two-incident shift: T04 (sample timing) and syn T07 that the camera closes alone.
SHIFT = sorted(
    [
        *T04,
        state(5_000, "occupied", "T07"),
        state(40_000, "dirty", "T07"),
        ev("cleaning_opened", 70_000, "T07"),
        ev("cleaning_resolved", 100_000, "T07"),
        state(100_000, "clear", "T07"),
    ],
    key=lambda e: (e.ts_ms, e.event_id),
)


def test_board_closes_the_assignment_and_reports_measured_intervals_only() -> None:
    actions = [stored(req("acknowledge", 80_000), 0), stored(req("staff_completed", 85_000), 1)]

    at_90 = board(SHIFT, actions, 90_000)
    at_end = board(SHIFT, actions, 119_000)

    rows = {r.incident.table_id: r for r in at_90.incidents}
    assert rows["T04"].staff_status == "staff_completed"
    assert rows["T04"].assignment_active is False
    assert at_90.active_assignments == []
    w = at_90.workflow
    assert (w.alerts_opened, w.outstanding, w.unassigned, w.awaiting_verification) == (2, 1, 1, 1)
    assert w.alert_to_claim.median_ms == 4_000
    assert w.assignment_to_completion.median_ms == 5_000
    e = at_end.workflow
    assert e.outstanding == 0
    assert e.completions.model_dump() == {
        "staff_completed": 1,
        "camera_verified_after_staff": 1,
        "staff_only_unverified": 0,
        "camera_only": 1,
    }
    assert e.completion_to_verification.median_ms == 34_000
    assert sorted([e.alert_to_ready.min_ms, e.alert_to_ready.max_ms]) == [30_000, 43_000]
    # Dirty-to-ready only where the dirty start was observed: T04 88 s, T07 60 s.
    assert (e.dirty_to_ready.min_ms, e.dirty_to_ready.max_ms) == (60_000, 88_000)
    assert any("not hands-on cleaning time" in n for n in e.notes)


def test_board_lists_active_assignments_and_review_counts() -> None:
    actions = [stored(req("acknowledge", 80_000), 0)]

    b = board(SHIFT, actions, 90_000)

    assert [(a.actor_id, a.table_id, a.since_ms) for a in b.active_assignments] == [
        ("staff-A", "T04", 80_000)
    ]
    review = board(
        SHIFT,
        [*actions, stored(req("staff_completed", 85_000), 1)],
        116_000,
    )
    assert review.workflow.requiring_review == 1
    assert review.workflow.completions.staff_only_unverified == 1
