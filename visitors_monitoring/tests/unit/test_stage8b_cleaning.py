"""Stage 8B: one consistent cleaning workflow from producer events to manager figures.

Every scenario is a hand-built, labelled synthetic event list (run "syn_s8b"); nothing
here is camera inference. The scenarios follow the workflow

    customer leaves -> dirty -> alert -> accepted -> marked cleaned -> camera verified

and its exceptions: camera first, monitoring switched off (new and legacy form),
reoccupation before clearing, camera dropout, duplicates and seeking backwards.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from pydantic import ValidationError

from delever_visitors.core.errors import ExternalEventFormatError
from delever_visitors.domain.actions import (
    ActionRequest,
    IncidentAction,
    InvalidIncidentActionError,
    check_action,
    incident_facts,
    incident_state,
)
from delever_visitors.domain.analytics.inventory import CameraInventory, InventoryTable
from delever_visitors.domain.analytics.models import CleaningIncident
from delever_visitors.domain.analytics.projection import Projection, incidents_response, project
from delever_visitors.domain.analytics.session_board import session_board
from delever_visitors.domain.analytics.timeline import resolve_timeline
from delever_visitors.domain.events import Event, is_dismissal, parse_event
from delever_visitors.integrations.table_pipeline_jsonl import parse_table_event_line

RUN, CAM, TABLE, INC = "syn_s8b", "G421", "T03", "inc_T03"
T0 = datetime(2026, 12, 20, 9, 0, tzinfo=UTC)
GRACE = 30_000


# --- Builders -------------------------------------------------------------------------------


def state(ts: int, new: str, prev: str | None = None, **extra: Any) -> Event:
    data: dict[str, Any] = {
        "event_id": extra.pop("event_id", f"t_{TABLE}_{ts}_{new}"),
        "run_id": RUN,
        "camera_id": CAM,
        "ts_ms": ts,
        "type": "table_state",
        "source": "table_pipeline",
        "table_id": TABLE,
        "state": new,
        **extra,
    }
    if prev is not None:
        data["prev_state"] = prev
    return parse_event(data)


def clean(kind: str, ts: int, **extra: Any) -> Event:
    data: dict[str, Any] = {
        "event_id": extra.pop("event_id", f"c_{kind}_{ts}"),
        "run_id": RUN,
        "camera_id": CAM,
        "ts_ms": ts,
        "type": kind,
        "source": "table_pipeline",
        "table_id": TABLE,
        "incident_id": INC,
        **extra,
    }
    if kind in ("cleaning_opened", "cleaning_resolved", "cleaning_dismissed"):
        data.setdefault("duration_ms", 0)
    return parse_event(data)


# Guests seated 0-40 s, last seen at 40 s, classified dirty at 65 s (25 s grace), alert
# at 100 s after 60 s of observed dirty time counted from the departure (contract 1.1).
BASE = [
    state(0, "occupied", reason="guests_seated"),
    state(65_000, "dirty", "occupied", reason="departure_with_items", departure_ms=40_000),
    clean(
        "cleaning_opened",
        100_000,
        duration_ms=60_000,
        dirty_since_ms=40_000,
        reason="dirty_threshold_exceeded",
    ),
]
RESOLVED = [
    *BASE,
    clean(
        "cleaning_resolved",
        150_000,
        duration_ms=104_000,
        dirty_since_ms=40_000,
        clear_since_ms=144_000,
        reason="sustained_clear_verified",
    ),
    state(150_000, "clear", "dirty", reason="table_cleared"),
]
DISMISSED = [
    *BASE,
    clean(
        "cleaning_dismissed",
        130_000,
        duration_ms=90_000,
        dirty_since_ms=40_000,
        reason="dirty_monitoring_disabled",
    ),
    state(130_000, "clear", "dirty", reason="dirty_monitoring_disabled"),
]
# The exact shape unoccupied_tables e128e89 emitted before contract 1.1.
LEGACY_DISMISSED = [
    *BASE,
    clean("cleaning_resolved", 130_000, duration_ms=90_000, reason="dirty_disabled_by_system"),
    state(130_000, "clear", "dirty", reason="dirty_disabled_by_system"),
]
REOCCUPIED = [
    *BASE,
    state(120_000, "occupied", "dirty", reason="reoccupied_before_clearing"),
    clean(
        "review_needed",
        120_000,
        duration_ms=80_000,
        dirty_since_ms=40_000,
        reason="reoccupied_before_clearing",
    ),
]
INVENTORY = {
    CAM: CameraInventory(
        camera_id=CAM,
        source="g421.json",
        tables=(
            InventoryTable(
                table_id=TABLE,
                zone="center_hall",
                seat_count=2,
                table_outline=((0.3, 0.4), (0.4, 0.4), (0.4, 0.45)),
            ),
        ),
    )
}


def at(events: list[Event], as_of: int) -> Projection:
    timeline = resolve_timeline(as_of, run_duration_ms=300_000, latest_event_ms=None)
    return project(events, run_id=RUN, timeline=timeline, inventories=INVENTORY)


def inc(projection: Projection) -> CleaningIncident:
    return next(i for i in projection.incidents if i.incident_id == INC)


def request(kind: str, ts: int, actor: str = "staff-A", session: str = "s1") -> ActionRequest:
    return ActionRequest(
        session_id=session,
        camera_id=CAM,
        action_type=kind,  # type: ignore[arg-type]
        actor_id=actor,
        recording_ts_ms=ts,
        idempotency_key=f"k-{kind}-{ts}-{actor}",
    )


def stored(req: ActionRequest, n: int) -> IncidentAction:
    return IncidentAction(
        action_id=f"a{n}",
        session_id=req.session_id,
        run_id=RUN,
        camera_id=req.camera_id,
        incident_id=INC,
        table_id=TABLE,
        action_type=req.action_type,
        actor_id=req.actor_id,
        actor_verified=False,
        recording_ts_ms=req.recording_ts_ms,
        idempotency_key=req.idempotency_key,
        note=None,
        created_at=T0 + timedelta(seconds=n),
        verification_grace_ms=GRACE if req.action_type == "staff_completed" else None,
    )


def staff_flow(*steps: tuple[str, int]) -> list[IncidentAction]:
    return [stored(request(kind, ts), n) for n, (kind, ts) in enumerate(steps)]


def board(
    events: list[Event], actions: list[IncidentAction], as_of: int, camera_verification: bool = True
) -> Any:
    """Stage 8B semantics with camera verification switched on (the 8B.1 MVP default is
    off; see test_stage8b1_mvp.py)."""
    projection = at(events, as_of)
    states = {
        (t.camera_id, t.table_id): (t.current_state if t.observed else None)
        for t in projection.tables
    }
    return session_board(
        "s1",
        incidents_response(projection),
        actions,
        table_states=states,
        verification_grace_ms=GRACE,
        camera_verification=camera_verification,
    )


# --- Genuine resolution and timing definitions -----------------------------------------------


def test_genuine_cleaning_resolution_reports_every_instant_separately() -> None:
    found = inc(at(RESOLVED, 160_000))

    assert (found.status, found.active, found.camera_verified) == ("resolved", False, True)
    assert found.departure_at_ms == 40_000  # customer departure (producer)
    assert found.dirty_since_ms == 65_000  # dirty classification
    assert found.departure_to_dirty_ms == 25_000
    assert found.opened_at_ms == 100_000  # alert
    assert found.dirty_to_open_ms == 35_000
    assert found.camera_clear_since_ms == 144_000  # clear surface first seen
    assert found.resolved_at_ms == found.ended_at_ms == 150_000  # clearance confirmed
    assert found.alert_to_resolution_ms == 50_000
    assert found.dirty_to_resolution_ms == 85_000
    # Producer durations keep their own meaning and are never "corrected".
    assert found.producer_open_duration_ms == 60_000  # observed dirty time since departure
    assert found.producer_resolution_duration_ms == 104_000  # clear_since - dirty_since
    assert found.producer_dirty_since_ms == 40_000
    assert found.unobserved_ms == 0
    assert found.diagnostic_codes == []


def test_producer_duration_consistency_is_checked_against_its_own_fields() -> None:
    bad = [
        *BASE[:2],
        clean("cleaning_opened", 100_000, duration_ms=70_000, dirty_since_ms=40_000),
        clean(
            "cleaning_resolved",
            150_000,
            reason="sustained_clear_verified",
            duration_ms=1,
            dirty_since_ms=40_000,
            clear_since_ms=144_000,
        ),
    ]
    codes = inc(at(bad, 160_000)).diagnostic_codes
    assert codes == [
        "producer_open_duration_inconsistent",
        "producer_resolution_duration_inconsistent",
    ]


def test_staff_completion_before_camera_confirmation() -> None:
    actions = staff_flow(("acknowledge", 105_000), ("staff_completed", 140_000))

    waiting = board(RESOLVED, actions, 145_000).incidents[0]
    assert waiting.staff_status == "staff_completed"
    assert waiting.verification.status == "pending"
    assert waiting.assignment_active is False

    done = board(RESOLVED, actions, 160_000)
    row = done.incidents[0]
    assert (row.staff_status, row.verification.status) == ("resolved", "verified")
    assert row.verification.completion_to_verification_ms == 10_000
    w = done.workflow
    assert w.completions.camera_verified_after_staff == 1
    assert w.alert_to_claim.median_ms == 5_000
    assert w.assignment_to_completion.median_ms == 35_000
    assert w.alert_to_ready.median_ms == 50_000
    assert w.dirty_to_ready.median_ms == 85_000
    assert w.departure_to_dirty.median_ms == 25_000
    assert w.dirty_to_alert.median_ms == 35_000
    assert (w.monitoring_disabled, w.reoccupied, w.requiring_review) == (0, 0, 0)


def test_camera_confirmation_before_staff_completion() -> None:
    claim = stored(request("acknowledge", 105_000), 0)
    late = request("staff_completed", 155_000)
    with pytest.raises(InvalidIncidentActionError) as raised:
        check_action(incident_facts(RUN, INC, CAM, RESOLVED), [claim], late)
    assert raised.value.reason == "already_resolved"

    row = board(RESOLVED, [claim], 160_000).incidents[0]
    assert (row.staff_status, row.verification.status) == ("resolved", "camera_only")
    assert row.assignment_active is False


# --- Monitoring disabled is never a cleaning ---------------------------------------------------


@pytest.mark.parametrize("events", [DISMISSED, LEGACY_DISMISSED], ids=["contract_1_1", "legacy"])
def test_disabling_monitoring_dismisses_without_counting_a_cleaning(events: list[Event]) -> None:
    projection = at(events, 160_000)
    found = inc(projection)

    assert (found.status, found.active, found.camera_verified) == ("dismissed", False, False)
    assert found.resolved_at_ms is None
    assert found.alert_to_resolution_ms is None
    assert found.dirty_to_resolution_ms is None
    assert found.dismissed_at_ms == found.ended_at_ms == 130_000
    perf = projection.performance
    assert (perf.resolved_incidents, perf.dismissed_incidents) == (0, 1)
    assert perf.alert_to_resolution.count == 0
    assert perf.dirty_to_clear.count == 0  # the dismissal's clear state is not a clearance
    table = next(t for t in projection.tables if t.table_id == TABLE)
    assert table.dirty_monitoring == "disabled"
    assert table.dirty_monitoring_disabled_at_ms == 130_000
    assert table.available is True  # vacant and nothing open, just not monitored
    if events is LEGACY_DISMISSED:
        assert "legacy_dismissal_as_resolution" in found.diagnostic_codes


@pytest.mark.parametrize("events", [DISMISSED, LEGACY_DISMISSED], ids=["contract_1_1", "legacy"])
def test_monitoring_disabled_during_an_active_assignment(events: list[Event]) -> None:
    actions = staff_flow(("acknowledge", 105_000), ("staff_completed", 120_000))

    result = board(events, actions, 160_000)
    row = result.incidents[0]
    assert row.staff_status == "dismissed"
    assert row.verification.status == "monitoring_disabled"
    assert row.verification.verified_at_ms is None
    assert row.completion is not None  # the manual completion is preserved
    assert row.assignment_active is False
    w = result.workflow
    assert w.completions.camera_verified_after_staff == 0
    assert w.completions.camera_only == 0
    assert w.completions.staff_only_unverified == 1
    assert w.alert_to_ready.count == 0
    assert w.completion_to_verification.count == 0
    assert w.monitoring_disabled == 1

    with pytest.raises(InvalidIncidentActionError) as raised:
        check_action(
            incident_facts(RUN, INC, CAM, events), [], request("acknowledge", 131_000, "staff-B")
        )
    assert raised.value.reason == "monitoring_disabled"


def test_legacy_and_new_dismissal_events_are_classified_alike() -> None:
    assert is_dismissal(DISMISSED[3])
    assert is_dismissal(LEGACY_DISMISSED[3])
    assert not is_dismissal(RESOLVED[3])


# --- Reoccupation before clearing --------------------------------------------------------------


def test_reoccupation_ends_the_assignment_and_leaves_a_review_record() -> None:
    actions = staff_flow(("acknowledge", 105_000))
    result = board(REOCCUPIED, actions, 125_000)
    row = result.incidents[0]

    assert row.incident.status == "review"
    assert row.incident.active is False
    assert row.staff_status == "reoccupied"
    assert row.verification.status == "reoccupied"
    assert row.assignment_active is False
    assert result.active_assignments == []
    assert result.workflow.reoccupied == 1
    assert result.workflow.requiring_review == 1
    assert result.workflow.outstanding == 0

    for kind in ("staff_completed", "still_in_use"):
        with pytest.raises(InvalidIncidentActionError) as raised:
            check_action(incident_facts(RUN, INC, CAM, REOCCUPIED), actions, request(kind, 121_000))
        assert raised.value.reason == "reoccupied"

    state_at = incident_state(incident_facts(RUN, INC, CAM, REOCCUPIED), "s1", actions, 125_000)
    assert state_at.staff_status == "reoccupied"
    assert state_at.elapsed_since_open_ms is None


def test_a_review_is_visible_in_the_attention_list() -> None:
    projection = at(REOCCUPIED, 125_000)
    assert [a.kind for a in projection.attention][:1] == ["cleaning_review"]
    table = next(t for t in projection.tables if t.table_id == TABLE)
    assert table.active_incident_id is None
    assert table.current_state.value == "occupied"


# --- Camera dropout ----------------------------------------------------------------------------


def test_camera_dropout_does_not_restart_the_dirty_episode() -> None:
    events = [
        *BASE[:2],
        state(80_000, "unknown", "dirty", reason="camera_dropout"),
        state(92_000, "dirty", "unknown", reason="visibility_restored"),
        BASE[2],
        state(110_000, "unknown", "dirty", reason="occlusion"),
        state(118_000, "dirty", "unknown", reason="visibility_restored"),
        clean("cleaning_resolved", 150_000, duration_ms=104_000, reason="sustained_clear_verified"),
        state(150_000, "clear", "dirty", reason="table_cleared"),
    ]
    found = inc(at(events, 160_000))

    assert found.dirty_since_ms == 65_000  # the episode's classification, not 92 s
    assert found.dirty_start_observed is True
    assert found.unobserved_ms == 20_000  # 80-92 s and 110-118 s
    assert found.status == "resolved"


def test_completion_while_the_camera_cannot_see_the_table_is_unavailable_not_verified() -> None:
    events = [*BASE, state(110_000, "unknown", "dirty", reason="camera_dropout")]
    actions = staff_flow(("acknowledge", 105_000), ("staff_completed", 115_000))

    row = board(events, actions, 200_000).incidents[0]
    assert row.verification.status == "unavailable"
    assert row.completion is not None
    assert row.incident.status == "open"


# --- Duplicates and seeking ---------------------------------------------------------------


def test_duplicate_alerts_and_outcomes_keep_the_first_and_are_diagnosed() -> None:
    events = [
        *DISMISSED,
        clean("cleaning_opened", 101_000, event_id="again", duration_ms=61_000),
        clean("cleaning_resolved", 140_000, duration_ms=1),
        BASE[2],  # the identical event delivered twice
    ]
    projection = at(events, 160_000)

    assert len(projection.incidents) == 1
    found = inc(projection)
    assert found.status == "dismissed"
    assert found.opened_at_ms == 100_000
    assert "event_after_dismissal" in found.diagnostic_codes
    assert projection.performance.opened_incidents == 1


@pytest.mark.parametrize("events", [RESOLVED, DISMISSED, REOCCUPIED], ids=["res", "dis", "rev"])
def test_seeking_backwards_reopens_the_incident(events: list[Event]) -> None:
    for as_of, status in [(160_000, None), (110_000, "open"), (160_000, None), (90_000, None)]:
        projection = at(events, as_of)
        found = [i for i in projection.incidents if i.incident_id == INC]
        if as_of < 100_000:
            assert found == []
        elif status == "open":
            assert found[0].status == "open"
            assert found[0].active
        else:
            assert found[0].status != "open"
            assert not found[0].active


# --- Contract validation ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("extra", "message"),
    [
        ({"type": "table_state", "state": "clear", "departure_ms": 1}, "only allowed on a dirty"),
        ({"type": "table_state", "state": "dirty", "departure_ms": 9_999}, "not be later"),
        (
            {
                "type": "cleaning_opened",
                "incident_id": "i",
                "duration_ms": 0,
                "dirty_since_ms": 9_999,
            },
            "not be later",
        ),
        (
            {
                "type": "cleaning_resolved",
                "incident_id": "i",
                "duration_ms": 0,
                "dirty_since_ms": 500,
                "clear_since_ms": 100,
            },
            "not be earlier",
        ),
    ],
)
def test_contract_1_1_timing_fields_are_validated(extra: dict[str, Any], message: str) -> None:
    data = {
        "event_id": "e",
        "run_id": RUN,
        "camera_id": CAM,
        "ts_ms": 1_000,
        "source": "table_pipeline",
        "table_id": TABLE,
        **extra,
    }
    with pytest.raises(ValidationError, match=message):
        parse_event(data)


def test_producer_cannot_set_the_importer_owned_camera_field() -> None:
    line = (
        '{"run_id":"r","event_id":"e","ts_ms":1,"camera_id":"G421","type":"table_state",'
        '"table_id":"T1","state":"clear","producer_camera_id":"cam_g421"}'
    )
    with pytest.raises(ExternalEventFormatError, match="adapter-owned"):
        parse_table_event_line(line)


def test_cleaning_dismissed_line_parses_from_the_producer_format() -> None:
    line = (
        '{"run_id":"r","event_id":"c_T03_130000_x","ts_ms":130000,"camera_id":"G421",'
        '"type":"cleaning_dismissed","table_id":"T03","incident_id":"inc_T03_100000_y",'
        '"duration_ms":90000,"dirty_since_ms":40000,"confidence":1.0,'
        '"reason":"dirty_monitoring_disabled"}'
    )
    event = parse_table_event_line(line)
    assert event.type == "cleaning_dismissed"
    assert is_dismissal(event)


# --- Only sustained_clear_verified is a camera confirmation ---------------------------------


@pytest.mark.parametrize("reason", [None, "synthetic_clear_verified", "table_cleared"])
def test_a_resolution_without_the_clearance_reason_is_not_a_confirmation(
    reason: str | None,
) -> None:
    extra = {} if reason is None else {"reason": reason}
    events = [*BASE, clean("cleaning_resolved", 150_000, duration_ms=104_000, **extra)]
    actions = staff_flow(("acknowledge", 105_000), ("staff_completed", 140_000))

    found = inc(at(events, 160_000))
    assert (found.status, found.active, found.camera_verified) == ("unconfirmed", False, False)
    assert found.resolved_at_ms is None
    assert found.alert_to_resolution_ms is None
    assert found.turnaround_ms is None
    assert "resolution_without_confirmed_reason" in found.diagnostic_codes
    assert at(events, 160_000).performance.unconfirmed_incidents == 1
    assert at(events, 160_000).performance.resolved_incidents == 0

    row = board(events, actions, 160_000).incidents[0]
    assert (row.staff_status, row.verification.status) == ("unconfirmed", "not_confirmed")
    assert row.completion is not None  # manual completion kept, unverified
    w = board(events, actions, 160_000).workflow
    assert (w.completions.camera_verified_after_staff, w.requiring_review) == (0, 1)
    with pytest.raises(InvalidIncidentActionError) as raised:
        check_action(
            incident_facts(RUN, INC, CAM, events), actions[:1], request("still_in_use", 151_000)
        )
    assert raised.value.reason == "closed_unconfirmed"


# --- Turnaround metrics -----------------------------------------------------------------------


def test_occupancy_dirty_duration_and_turnaround_need_producer_evidence() -> None:
    seated = state(12_000, "occupied", reason="guests_seated", arrival_ms=0)
    with_arrival = [seated, *RESOLVED[1:]]
    found = inc(at(with_arrival, 160_000))
    assert found.arrival_at_ms == 0
    assert found.occupancy_duration_ms == 40_000  # arrival 0 -> departure 40 s
    assert found.dirty_duration_ms == 104_000  # departure 40 s -> first clear frame 144 s
    assert found.turnaround_ms == 110_000  # departure 40 s -> camera confirmation 150 s
    w = board(with_arrival, [], 160_000).workflow
    assert (w.occupancy_duration.median_ms, w.turnaround.median_ms) == (40_000, 110_000)

    # Without producer instants nothing is invented.
    legacy = [
        state(0, "occupied"),
        state(65_000, "dirty", "occupied"),
        clean("cleaning_opened", 100_000, duration_ms=60_000),
        clean("cleaning_resolved", 150_000, duration_ms=1, reason="sustained_clear_verified"),
    ]
    old = inc(at(legacy, 160_000))
    assert (old.occupancy_duration_ms, old.dirty_duration_ms, old.turnaround_ms) == (
        None,
        None,
        None,
    )
    assert old.alert_to_resolution_ms == 50_000  # timestamp differences still reported


def test_arrival_ms_only_on_an_occupied_state() -> None:
    with pytest.raises(ValidationError, match="only allowed on an occupied"):
        state(12_000, "clear", arrival_ms=0)
