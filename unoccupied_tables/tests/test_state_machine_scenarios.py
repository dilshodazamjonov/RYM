"""Scripted scenario tests for TableStateMachine (Task 6).

Covers all required operational scenarios with explicit expected incident results:
1. Brief absence
2. Passing waiter (clear table & dirty table with open incident)
3. Clearing waiter (dirty -> cleaning_opened -> waiter clears -> cleaning_resolved)
4. Camera dropout (during occupied, before cleaning alert, and during open incident)
5. Reoccupation before clearing (review_needed)
6. Low-confidence / occlusion hysteresis & deterministic replay IDs
"""

from __future__ import annotations

from pathlib import Path

from delever_vision.config import StateMachineConfig
from delever_vision.events import TableEvent, TableState, read_events_jsonl, write_events_jsonl
from delever_vision.state_machine import TableObservation, TableStateMachine


def _run_segment(
    sm: TableStateMachine,
    start_ms: int,
    end_ms: int,
    step_ms: int = 1000,
    **obs_kwargs,
) -> list[TableEvent]:
    """Feed observations at regular video timestamps [start_ms, end_ms] inclusive."""
    emitted: list[TableEvent] = []
    for ts in range(start_ms, end_ms + 1, step_ms):
        emitted.extend(sm.update(TableObservation(ts_ms=ts, **obs_kwargs)))
    return emitted


def _make_config() -> StateMachineConfig:
    return StateMachineConfig(
        occupied_enter_ms=5000,
        absence_grace_ms=15000,
        reoccupy_dirty_confirm_ms=10000,
        dirty_confirm_ms=3000,
        clear_confirm_ms=5000,
        cleaning_alert_delay_ms=60000,
        vote_window_size=3,
        items_enter_votes=2,
        items_exit_votes=0,
        seated_enter_votes=2,
        seated_exit_votes=0,
        min_confidence_enter_unknown=0.35,
        min_confidence_exit_unknown=0.45,
        max_occlusion_enter_unknown=0.55,
        max_occlusion_exit_unknown=0.40,
        unknown_enter_ms=2000,
        unknown_exit_ms=2000,
        max_frame_gap_ms=3000,
    )


def test_brief_absence_keeps_occupied_and_emits_no_incident() -> None:
    """Scenario 1: Guest leaves seat for 10s (<15s grace) and returns.

    Expected incident result: NO state drop to dirty, NO cleaning_opened, NO review_needed.
    """
    sm = TableStateMachine(
        run_id="test_brief_absence",
        camera_id="hall",
        table_id="T04",
        config=_make_config(),
        initial_state=TableState.OCCUPIED,
    )

    # Seated steadily 0..20s
    _run_segment(
        sm, 0, 20_000, seated_person_present=True, person_in_table_area=True, items_present=True
    )
    # Brief absence 21..30s (10s < 15s grace period) with dishes remaining
    _run_segment(
        sm, 21_000, 30_000, seated_person_present=False, person_in_table_area=False, items_present=True
    )
    # Guest returns 31..45s
    _run_segment(
        sm, 31_000, 45_000, seated_person_present=True, person_in_table_area=True, items_present=True
    )

    assert sm.state == TableState.OCCUPIED
    assert sm.open_incident is None
    assert sm.events == []


def test_passing_waiter_does_not_trigger_occupied_or_corrupt_incident() -> None:
    """Scenario 2: Waiter walks past a clear table and past a dirty table with an open incident.

    Expected incident result:
    - Clear table: stays clear, zero occupied events, zero incidents.
    - Dirty table: keeps exact same single open incident, no false occupied/review_needed/resolved.
    """
    # Part A: Passing waiter near a clear table (2.5s overlap < 5s occupied_enter_ms)
    sm_clear = TableStateMachine(
        run_id="test_waiter_clear",
        camera_id="hall",
        table_id="T02",
        config=_make_config(),
        initial_state=TableState.CLEAR,
    )
    _run_segment(sm_clear, 0, 10_000, step_ms=500, seated_person_present=False, items_present=False)
    _run_segment(
        sm_clear,
        10_500,
        13_000,
        step_ms=500,
        seated_person_present=True,
        person_in_table_area=True,
        items_present=False,
    )
    _run_segment(sm_clear, 13_500, 25_000, step_ms=500, seated_person_present=False, items_present=False)

    assert sm_clear.state == TableState.CLEAR
    assert sm_clear.events == []

    # Part B: Passing waiter near a dirty table with an open cleaning incident
    sm_dirty = TableStateMachine(
        run_id="test_waiter_dirty",
        camera_id="hall",
        table_id="T04",
        config=_make_config(),
        initial_state=TableState.OCCUPIED,
    )
    # Occupied 0..10s, then guests leave with items at 11s -> dirty at 26s -> incident at ~71s
    _run_segment(
        sm_dirty, 0, 10_000, seated_person_present=True, person_in_table_area=True, items_present=True
    )
    _run_segment(
        sm_dirty, 11_000, 75_000, seated_person_present=False, person_in_table_area=False, items_present=True
    )
    assert sm_dirty.open_incident is not None
    original_incident_id = sm_dirty.open_incident.incident_id

    # Waiter walks past for 3s (briefly occluding tabletop, dishes stay)
    _run_segment(
        sm_dirty,
        76_000,
        79_000,
        seated_person_present=False,
        person_in_table_area=True,
        items_present=True,
        occlusion_ratio=0.70,
    )
    # Waiter gone, dishes still visible
    _run_segment(
        sm_dirty, 80_000, 95_000, seated_person_present=False, person_in_table_area=False, items_present=True
    )

    assert sm_dirty.state == TableState.DIRTY
    assert sm_dirty.open_incident is not None
    assert sm_dirty.open_incident.incident_id == original_incident_id
    opened = [e for e in sm_dirty.events if e.type == "cleaning_opened"]
    resolved = [e for e in sm_dirty.events if e.type == "cleaning_resolved"]
    reviews = [e for e in sm_dirty.events if e.type == "review_needed"]
    assert len(opened) == 1
    assert len(resolved) == 0
    assert len(reviews) == 0


def test_clearing_waiter_resolves_single_incident_after_sustained_clear() -> None:
    """Scenario 3: Dirty table opens one incident, waiter clears dishes and leaves.

    Expected incident result:
    - Exactly one cleaning_opened and one cleaning_resolved sharing the same incident_id.
    - No false occupied or review_needed while waiter works around table.
    - Table ends in clear state with positive resolution duration.
    """
    sm = TableStateMachine(
        run_id="test_clearing_waiter",
        camera_id="hall",
        table_id="T04",
        config=_make_config(),
        initial_state=TableState.OCCUPIED,
    )

    # Guests seated 0..10s
    _run_segment(
        sm, 0, 10_000, seated_person_present=True, person_in_table_area=True, items_present=True
    )
    # Guests leave dishes behind 11..85s -> dirty at ~27s, cleaning_opened at ~72s
    _run_segment(
        sm, 11_000, 85_000, seated_person_present=False, person_in_table_area=False, items_present=True
    )
    assert sm.state == TableState.DIRTY
    assert sm.open_incident is not None
    incident_id = sm.open_incident.incident_id

    # Clearing waiter arrives 86..96s: stands over table (occludes & removes dishes)
    _run_segment(
        sm,
        86_000,
        92_000,
        seated_person_present=False,
        person_in_table_area=True,
        items_present=True,
        occlusion_ratio=0.65,
    )
    _run_segment(
        sm,
        93_000,
        96_000,
        seated_person_present=False,
        person_in_table_area=True,
        items_present=False,
        occlusion_ratio=0.35,
    )

    # Waiter steps away 97..110s: tabletop visibly clear & vacant for >= 5s
    _run_segment(
        sm, 97_000, 110_000, seated_person_present=False, person_in_table_area=False, items_present=False
    )

    assert sm.state == TableState.CLEAR
    assert sm.open_incident is None

    opened = [e for e in sm.events if e.type == "cleaning_opened"]
    resolved = [e for e in sm.events if e.type == "cleaning_resolved"]
    reviews = [e for e in sm.events if e.type == "review_needed"]
    assert len(opened) == 1
    assert len(resolved) == 1
    assert len(reviews) == 0
    assert opened[0].incident_id == resolved[0].incident_id == incident_id
    assert resolved[0].duration_ms is not None and resolved[0].duration_ms >= 60_000
    assert not any(
        e.type == "table_state" and e.state == TableState.OCCUPIED for e in sm.events
    )


def test_camera_dropout_pauses_timers_and_preserves_state_and_incidents() -> None:
    """Scenario 4: Camera dropout via frame loss and timestamp gap.

    Expected incident result:
    - During occupied: emits unknown, does NOT close visit or open incident on 25s dropout.
    - During dirty before threshold: pauses dirty timer during 45s dropout so no blind alert fires.
    - During open incident: emits unknown, keeps same incident open, no duplicate or false close.
    """
    # Part A: 25s dropout during occupied (> 15s absence grace)
    sm_occ = TableStateMachine(
        run_id="test_dropout_occ",
        camera_id="hall",
        table_id="T01",
        config=_make_config(),
        initial_state=TableState.OCCUPIED,
    )
    _run_segment(
        sm_occ, 0, 10_000, seated_person_present=True, person_in_table_area=True, items_present=True
    )
    # Camera drops out for 25s (frame_ok=False)
    _run_segment(sm_occ, 11_000, 35_000, frame_ok=False, confidence=0.0, occlusion_ratio=1.0)
    assert sm_occ.state == TableState.UNKNOWN
    # Feed recovers with guest still seated
    _run_segment(
        sm_occ, 36_000, 45_000, seated_person_present=True, person_in_table_area=True, items_present=True
    )
    assert sm_occ.state == TableState.OCCUPIED
    assert sm_occ.open_incident is None
    assert [e.state for e in sm_occ.events if e.type == "table_state"] == [
        TableState.UNKNOWN,
        TableState.OCCUPIED,
    ]
    assert not any(e.type != "table_state" for e in sm_occ.events)

    # Part B: Timestamp-gap dropout during dirty BEFORE cleaning_alert_delay_ms
    sm_dirty = TableStateMachine(
        run_id="test_dropout_dirty",
        camera_id="hall",
        table_id="T04",
        config=_make_config(),
        initial_state=TableState.DIRTY,
    )
    # 30s observed dirty (below 60s threshold)
    _run_segment(
        sm_dirty, 0, 30_000, seated_person_present=False, person_in_table_area=False, items_present=True
    )
    assert sm_dirty.open_incident is None

    # 45s timestamp gap (camera stream stalled from 30s to 75s) -> must NOT open alert at 75s!
    _run_segment(
        sm_dirty, 75_000, 80_000, seated_person_present=False, person_in_table_area=False, items_present=True
    )
    assert sm_dirty.state == TableState.DIRTY
    assert sm_dirty.open_incident is None  # Timer was paused during dropout!

    # Continue dirty for 35 more seconds -> reaches 60s observed dirty -> opens 1 incident
    _run_segment(
        sm_dirty, 81_000, 115_000, seated_person_present=False, person_in_table_area=False, items_present=True
    )
    assert sm_dirty.open_incident is not None
    inc_id = sm_dirty.open_incident.incident_id

    # Part C: Another 20s dropout while incident is open -> must NOT duplicate or close incident
    _run_segment(sm_dirty, 116_000, 135_000, frame_ok=False, confidence=0.0, occlusion_ratio=1.0)
    assert sm_dirty.state == TableState.UNKNOWN
    assert sm_dirty.open_incident is not None
    assert sm_dirty.open_incident.incident_id == inc_id

    _run_segment(
        sm_dirty, 136_000, 145_000, seated_person_present=False, person_in_table_area=False, items_present=True
    )
    assert sm_dirty.state == TableState.DIRTY
    assert len([e for e in sm_dirty.events if e.type == "cleaning_opened"]) == 1
    assert len([e for e in sm_dirty.events if e.type == "cleaning_resolved"]) == 0


def test_reoccupation_before_clearing_emits_review_needed() -> None:
    """New guests sit down at an uncleared table with an open incident -> review_needed."""
    sm = TableStateMachine(
        run_id="test_reoccupy",
        camera_id="hall",
        table_id="T04",
        config=_make_config(),
        initial_state=TableState.DIRTY,
    )
    _run_segment(
        sm, 0, 65_000, seated_person_present=False, person_in_table_area=False, items_present=True
    )
    assert sm.open_incident is not None
    inc_id = sm.open_incident.incident_id

    # New party sits down for 12s while dishes are still there
    _run_segment(
        sm, 66_000, 80_000, seated_person_present=True, person_in_table_area=True, items_present=True
    )
    assert sm.state == TableState.OCCUPIED
    assert sm.open_incident is None
    reviews = [e for e in sm.events if e.type == "review_needed"]
    assert len(reviews) == 1
    assert reviews[0].incident_id == inc_id
    assert not any(e.type == "cleaning_resolved" for e in sm.events)


def test_low_confidence_hysteresis_and_replay_idempotency(tmp_path: Path) -> None:
    """Single-frame low confidence is ignored; sustained low confidence emits unknown; replay IDs match."""
    def run_once() -> list[TableEvent]:
        sm = TableStateMachine(
            run_id="demo_replay",
            camera_id="hall",
            table_id="T01",
            config=_make_config(),
            initial_state=TableState.CLEAR,
        )
        _run_segment(sm, 0, 5_000, confidence=0.9)
        # Single 1s dip below 0.35 (< 2s unknown_enter_ms) -> should NOT enter unknown
        sm.update(TableObservation(ts_ms=6_000, confidence=0.20))
        assert sm.state == TableState.CLEAR
        _run_segment(sm, 7_000, 10_000, confidence=0.9)
        # Sustained 3s low confidence -> enters unknown
        _run_segment(sm, 11_000, 14_000, confidence=0.20)
        assert sm.state == TableState.UNKNOWN
        # Confidence hovers in hysteresis deadband (0.40, between 0.35 and 0.45) -> stays unknown
        _run_segment(sm, 15_000, 18_000, confidence=0.40)
        assert sm.state == TableState.UNKNOWN
        # Confidence recovers >= 0.45 for >= 2s -> restores clear
        _run_segment(sm, 19_000, 23_000, confidence=0.85)
        assert sm.state == TableState.CLEAR
        return sm.events

    events_run1 = run_once()
    events_run2 = run_once()
    assert [e.event_id for e in events_run1] == [e.event_id for e in events_run2]

    # Duplicate write deduplicates cleanly
    out_file = tmp_path / "events.jsonl"
    written = write_events_jsonl([*events_run1, *events_run2], out_file)
    loaded = read_events_jsonl(out_file)
    assert written == len(events_run1) == len(loaded)
