"""Pure analytics projections (domain.analytics): tables, incidents, visitors, replay.

No database or API: events are built with the Stage 1 models and projected at a
recording instant, exactly as the service does after loading them.
"""

import random
from pathlib import Path
from typing import Any

import pytest

from delever_visitors.domain.analytics.inventory import (
    CameraInventory,
    InventoryTable,
    parse_run_inventory,
)
from delever_visitors.domain.analytics.models import CleaningIncident, TableSnapshot
from delever_visitors.domain.analytics.projection import (
    Projection,
    incidents_response,
    overview_response,
    project,
    visitors_response,
)
from delever_visitors.domain.analytics.replay import Replay
from delever_visitors.domain.analytics.timeline import resolve_timeline
from delever_visitors.domain.events import Event, parse_event
from delever_visitors.domain.tables import TableState
from delever_visitors.integrations.table_pipeline_jsonl import read_table_events_jsonl

RUN = "r1"
REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
OTABEK_SAMPLE = REPOSITORY_ROOT / "unoccupied_tables" / "handoff" / "sample_table_events.jsonl"


# --- Builders -----------------------------------------------------------------------------


def state(ts: int, table: str, new: str, prev: str | None = None, **extra: Any) -> Event:
    data: dict[str, Any] = {
        "event_id": f"t_{table}_{ts}_{new}",
        "run_id": RUN,
        "camera_id": extra.pop("camera_id", "hall"),
        "ts_ms": ts,
        "type": "table_state",
        "source": "table_pipeline",
        "table_id": table,
        "state": new,
        "confidence": extra.pop("confidence", 1.0),
        **extra,
    }
    if prev is not None:
        data["prev_state"] = prev
    return parse_event(data)


def cleaning(kind: str, ts: int, table: str, incident: str, **extra: Any) -> Event:
    prefix = {"cleaning_opened": "o", "review_needed": "v", "cleaning_resolved": "r"}[kind]
    data: dict[str, Any] = {
        "event_id": extra.pop("event_id", f"c{prefix}_{table}_{ts}"),
        "run_id": RUN,
        "camera_id": extra.pop("camera_id", "hall"),
        "ts_ms": ts,
        "type": kind,
        "source": "table_pipeline",
        "table_id": table,
        "incident_id": incident,
        **extra,
    }
    if kind != "review_needed":
        data.setdefault("duration_ms", 0)
    if kind == "cleaning_resolved":
        # The producer's clearance rule; only this reason is a camera confirmation.
        data.setdefault("reason", "sustained_clear_verified")
    return parse_event(data)


def visitor(kind: str, ts: int, track: str, zone: str | None = None, camera: str = "G421") -> Event:
    data: dict[str, Any] = {
        "event_id": f"v_{track}_{ts}_{kind}",
        "run_id": RUN,
        "camera_id": camera,
        "ts_ms": ts,
        "type": kind,
        "source": "visitor_pipeline",
        "track_id": track,
    }
    if zone is not None:
        data["zone_id"] = zone
    return parse_event(data)


def run_at(
    events: list[Event],
    as_of: int | None,
    *,
    inventories: dict[str, CameraInventory] | None = None,
    camera_id: str | None = None,
    duration: int | None = None,
) -> Projection:
    latest = max((e.ts_ms for e in events if camera_id in (None, e.camera_id)), default=None)
    timeline = resolve_timeline(as_of, run_duration_ms=duration, latest_event_ms=latest)
    return project(
        events,
        run_id=RUN,
        timeline=timeline,
        inventories=inventories or {},
        camera_id=camera_id,
    )


def table(projection: Projection, table_id: str, camera: str = "hall") -> TableSnapshot:
    return next(t for t in projection.tables if (t.camera_id, t.table_id) == (camera, table_id))


def incident(projection: Projection, incident_id: str) -> CleaningIncident:
    return next(i for i in projection.incidents if i.incident_id == incident_id)


def hall_inventory(*tables: tuple[str, str, int, bool]) -> dict[str, CameraInventory]:
    return {
        "hall": CameraInventory(
            camera_id="hall",
            source="cfg.json",
            tables=tuple(
                InventoryTable(table_id=t, zone=z, seat_count=s, excluded=x)
                for t, z, s, x in tables
            ),
        )
    }


# --- Otabek's sample (the documented demo scenario) ---------------------------------------

requires_sample = pytest.mark.skipif(
    not OTABEK_SAMPLE.is_file(), reason="Otabek's handoff sample is not present"
)


@pytest.fixture
def sample() -> list[Event]:
    return list(read_table_events_jsonl(OTABEK_SAMPLE))


def sample_at(events: list[Event], as_of: int) -> Projection:
    timeline = resolve_timeline(as_of, run_duration_ms=None, latest_event_ms=119_000)
    return project(events, run_id="demo1", timeline=timeline, inventories={})


@requires_sample
@pytest.mark.parametrize(
    ("as_of", "status", "elapsed"),
    [
        (0, None, None),
        (2_000, None, None),
        (31_000, None, None),
        (60_000, None, None),
        (75_999, None, None),
        (76_000, "open", 0),
        (90_000, "open", 14_000),
        (96_000, "open", 20_000),
        (118_999, "open", 42_999),
        (119_000, "resolved", None),
        (120_000, "resolved", None),
    ],
)
def test_sample_t04_incident_lifecycle(
    sample: list[Event], as_of: int, status: str | None, elapsed: int | None
) -> None:
    projection = sample_at(sample, as_of)
    t04 = [i for i in projection.incidents if i.table_id == "T04"]

    if status is None:
        assert t04 == []
        assert projection.performance.active_incidents == 0
        return
    assert len(t04) == 1
    assert t04[0].status == status
    assert t04[0].elapsed_since_open_ms == elapsed
    assert projection.performance.active_incidents == (1 if status == "open" else 0)


@requires_sample
def test_sample_t04_durations_keep_producer_values_without_a_false_mismatch(
    sample: list[Event],
) -> None:
    """Stage 8B: producer durations keep their own meaning and are never compared with
    timestamp differences. cleaning_opened.duration_ms (60 s) is observed dirty time
    counted from the guests' departure, which the producer backdates before its dirty
    decision at 31 s; that was wrongly reported as a "mismatch" before."""
    resolved = incident(sample_at(sample, 120_000), "inc_T04_76000_d086020f")

    assert resolved.status == "resolved"
    assert resolved.camera_verified is True
    assert resolved.opened_at_ms == 76_000
    assert resolved.resolved_at_ms == 119_000
    assert resolved.ended_at_ms == 119_000
    assert resolved.alert_to_resolution_ms == 43_000
    assert resolved.dirty_since_ms == 31_000
    assert resolved.dirty_to_open_ms == 45_000
    assert resolved.dirty_to_resolution_ms == 88_000
    assert resolved.producer_open_duration_ms == 60_000  # unchanged
    assert resolved.producer_resolution_duration_ms == 98_000  # unchanged
    # The demo1 sample predates contract 1.1: no departure or clear-start instants.
    assert resolved.departure_at_ms is None
    assert resolved.producer_dirty_since_ms is None
    assert resolved.camera_clear_since_ms is None
    assert resolved.unobserved_ms == 0
    assert resolved.diagnostic_codes == []


def _dump(projection: Projection) -> Any:
    return (
        [t.model_dump() for t in projection.tables],
        [i.model_dump() for i in projection.incidents],
        projection.counts.model_dump(),
        [d.model_dump() for d in projection.diagnostics],
    )


@requires_sample
def test_sample_repeated_seeking_is_identical(sample: list[Event]) -> None:
    sequence = [90_000, 119_000, 31_000, 90_000, 0, 119_000, 90_000]
    results = {t: _dump(sample_at(sample, t)) for t in sorted(set(sequence))}

    for t in sequence:
        assert _dump(sample_at(sample, t)) == results[t]
    # Seeking back from 119 000 to 90 000 brings the open incident back.
    assert incident(sample_at(sample, 90_000), "inc_T04_76000_d086020f").status == "open"


@requires_sample
def test_sample_t02_unknown_interval(sample: list[Event]) -> None:
    during = table(sample_at(sample, 65_000), "T02")
    after = table(sample_at(sample, 119_000), "T02")

    assert during.current_state is TableState.UNKNOWN
    assert during.available is False
    assert during.state_since_ms == 60_000
    assert after.current_state is TableState.CLEAR
    assert after.state_since_observed is False  # restored after unknown
    assert after.utilization.unknown_ms == 8_000
    assert after.utilization.unobserved_ms == 2_000
    assert after.utilization.reliable_observed_ms == 109_000
    assert after.utilization.occupancy_pct == 0.0


@requires_sample
def test_sample_counts_at_key_instants(sample: list[Event]) -> None:
    at_60 = sample_at(sample, 60_000).counts
    at_119 = sample_at(sample, 119_000).counts

    assert (at_60.occupied, at_60.dirty, at_60.unknown, at_60.available) == (1, 1, 1, 0)
    assert (at_119.occupied, at_119.clear, at_119.available, at_119.dirty) == (0, 3, 3, 0)


# --- General ---------------------------------------------------------------------------------


def test_empty_run_has_an_empty_timeline() -> None:
    projection = run_at([], None)

    assert projection.timeline.as_of_ms == 0
    assert projection.timeline.as_of_source == "none"
    assert projection.tables == []
    assert projection.incidents == []
    assert projection.visitors == []
    assert projection.counts.monitored_tables == 0
    assert projection.performance.alert_to_resolution.count == 0
    assert projection.performance.alert_to_resolution.mean_ms is None


def test_future_events_never_leak_into_earlier_instants() -> None:
    events = [
        state(1_000, "T1", "occupied"),
        state(5_000, "T1", "dirty", "occupied"),
        cleaning("cleaning_opened", 9_000, "T1", "inc1"),
        cleaning("cleaning_resolved", 12_000, "T1", "inc1"),
        visitor("entered", 10_000, "G421-1", "door"),
    ]
    early = run_at(events, 4_999)

    assert table(early, "T1").current_state is TableState.OCCUPIED
    assert table(early, "T1").utilization.dirty_ms == 0
    assert early.incidents == []
    assert early.visitors == []
    assert early.diagnostics == []


def test_input_order_does_not_change_results() -> None:
    events = [
        state(1_000, "T1", "occupied"),
        state(5_000, "T1", "dirty", "occupied"),
        cleaning("cleaning_opened", 9_000, "T1", "inc1"),
        state(9_000, "T2", "clear"),
        visitor("entered", 9_000, "G421-1", "door"),
        cleaning("cleaning_resolved", 12_000, "T1", "inc1"),
        state(12_000, "T1", "clear", "dirty"),
    ]
    shuffled = list(events)
    random.Random(7).shuffle(shuffled)

    assert _dump(run_at(events, 20_000)) == _dump(run_at(shuffled, 20_000))


def test_equal_timestamps_apply_in_event_id_order() -> None:
    # Both events at 10 000: the state reflects every event at the instant.
    events = [
        state(0, "T1", "occupied"),
        state(10_000, "T1", "dirty", "occupied"),
        cleaning("cleaning_opened", 10_000, "T1", "inc1"),
    ]
    projection = run_at(events, 10_000)

    assert table(projection, "T1").current_state is TableState.DIRTY
    assert incident(projection, "inc1").status == "open"
    assert incident(projection, "inc1").dirty_since_ms == 10_000  # linked despite the tie


def test_duplicate_events_are_ignored_and_conflicts_reported() -> None:
    entered = visitor("entered", 1_000, "G421-1", "door")
    conflicting = parse_event({**entered.model_dump(mode="json"), "zone_id": "other"})
    projection = run_at([entered, entered, conflicting], 5_000)

    assert projection.visitors[0].entries == 1
    assert [d.code for d in projection.diagnostics] == ["conflicting_duplicate_event"]


def test_replay_refuses_out_of_order_application() -> None:
    replay = Replay({})
    replay.apply(state(5_000, "T1", "clear"))

    with pytest.raises(ValueError, match="order"):
        replay.apply(state(1_000, "T2", "clear"))


def test_multiple_cameras_are_isolated() -> None:
    events = [
        state(0, "T1", "dirty", camera_id="hall"),
        state(0, "T1", "clear", camera_id="patio"),
        cleaning("cleaning_opened", 1_000, "T1", "inc1", camera_id="hall"),
        cleaning("cleaning_opened", 2_000, "T1", "inc1", camera_id="patio", event_id="o2"),
        cleaning("cleaning_resolved", 3_000, "T1", "inc1", camera_id="patio"),
    ]
    projection = run_at(events, 4_000)
    statuses = {(i.camera_id, i.incident_id): i.status for i in projection.incidents}

    assert statuses == {("hall", "inc1"): "open", ("patio", "inc1"): "resolved"}
    assert table(projection, "T1", "hall").active_incident_id == "inc1"
    assert table(projection, "T1", "patio").active_incident_id is None
    patio_only = run_at(events, 4_000, camera_id="patio")
    assert {t.camera_id for t in patio_only.tables} == {"patio"}
    assert [i.camera_id for i in patio_only.incidents] == ["patio"]


def test_projection_is_deterministic() -> None:
    events = [state(0, "T1", "occupied"), visitor("cashier_visited", 3_000, "G421-2", "counter")]

    assert run_at(events, 10_000) == run_at(events, 10_000)


# --- Tables ----------------------------------------------------------------------------------


def test_inventory_tables_start_unknown_and_unobserved() -> None:
    inventory = hall_inventory(("T1", "window", 4, False), ("T9", "bar", 2, True))
    projection = run_at([], 30_000, inventories=inventory)
    t1 = table(projection, "T1")

    assert t1.current_state is TableState.UNKNOWN
    assert t1.observed is False
    assert t1.available is False
    assert (t1.zone, t1.seat_count) == ("window", 4)
    assert t1.utilization.unobserved_ms == 30_000
    assert t1.utilization.occupancy_pct is None
    assert projection.counts.monitored_tables == 1  # T9 is excluded
    assert projection.counts.never_observed == 1
    assert projection.counts.excluded_tables == 1
    assert projection.inventory.configured_tables_never_observed[0].table_id == "T1"


def test_tables_without_inventory_have_no_invented_location() -> None:
    projection = run_at([state(0, "T7", "clear")], 1_000)
    t7 = table(projection, "T7")

    assert (t7.in_inventory, t7.zone, t7.seat_count) == (False, None, None)
    assert projection.inventory.source == "none"
    assert projection.inventory.complete is False


def test_inventory_completeness() -> None:
    inventory = hall_inventory(("T1", "window", 4, False))
    complete = run_at([state(0, "T1", "clear")], 1_000, inventories=inventory)
    incomplete = run_at(
        [state(0, "T1", "clear"), state(0, "T2", "clear")], 1_000, inventories=inventory
    )

    assert complete.inventory.complete is True
    assert incomplete.inventory.complete is False
    assert [r.table_id for r in incomplete.inventory.tables_not_in_inventory] == ["T2"]


def test_mid_recording_first_observation_is_not_assumed_empty() -> None:
    projection = run_at([state(20_000, "T1", "occupied")], 50_000)
    util = table(projection, "T1").utilization

    assert util.unobserved_ms == 20_000
    assert util.occupied_ms == 30_000
    assert util.occupancy_pct == 100.0
    assert util.observation_coverage_pct == 60.0
    assert util.current_occupancy_ms == 30_000
    assert util.current_occupancy_start_observed is False


def test_occupied_to_dirty_to_clear_episode() -> None:
    events = [
        state(0, "T1", "clear"),
        state(10_000, "T1", "occupied", "clear"),
        state(40_000, "T1", "dirty", "occupied"),
        state(55_000, "T1", "clear", "dirty"),
    ]
    util = table(run_at(events, 60_000), "T1").utilization

    assert util.completed_occupancy_episodes.count == 1
    assert util.completed_occupancy_episodes.mean_ms == 30_000.0
    assert util.dirty_to_clear.count == 1
    assert util.dirty_to_clear.max_ms == 15_000
    assert (util.clear_ms, util.occupied_ms, util.dirty_ms) == (15_000, 30_000, 15_000)
    assert util.occupancy_pct == 50.0


def test_occupied_to_clear_episode() -> None:
    events = [
        state(0, "T1", "clear"),
        state(5_000, "T1", "occupied", "clear"),
        state(25_000, "T1", "clear", "occupied"),
    ]
    util = table(run_at(events, 30_000), "T1").utilization

    assert util.completed_occupancy_episodes.count == 1
    assert util.completed_occupancy_episodes.max_ms == 20_000
    assert util.current_occupancy_ms is None


def test_unknown_time_is_excluded_from_occupancy_and_breaks_episodes() -> None:
    events = [
        state(0, "T1", "clear"),
        state(10_000, "T1", "occupied", "clear"),
        state(20_000, "T1", "unknown", "occupied", confidence=0.0),  # camera dropout
        state(30_000, "T1", "occupied", "unknown"),  # visibility restored
        state(40_000, "T1", "clear", "occupied"),
    ]
    snapshot = table(run_at(events, 50_000), "T1")
    util = snapshot.utilization

    assert util.unknown_ms == 10_000
    assert util.reliable_observed_ms == 40_000
    assert util.occupancy_pct == 50.0
    # Neither half is a completed dining session: one end and one start were not seen.
    assert util.completed_occupancy_episodes.count == 0
    assert util.incomplete_occupancy_episodes == 2


def test_occupancy_underway_at_recording_start_is_incomplete() -> None:
    events = [state(0, "T1", "occupied"), state(30_000, "T1", "clear", "occupied")]
    util = table(run_at(events, 40_000), "T1").utilization

    assert util.completed_occupancy_episodes.count == 0
    assert util.incomplete_occupancy_episodes == 1


def test_repeated_state_does_not_reset_duration() -> None:
    events = [
        state(0, "T1", "clear"),
        state(5_000, "T1", "occupied", "clear"),
        state(15_000, "T1", "occupied"),  # repeated observation, no prev_state
    ]
    snapshot = table(run_at(events, 20_000), "T1")

    assert snapshot.state_since_ms == 5_000
    assert snapshot.observed_state_duration_ms == 15_000
    assert snapshot.latest_event_id == "t_T1_15000_occupied"


def test_prev_state_mismatch_is_reported_not_repaired() -> None:
    events = [state(0, "T1", "clear"), state(5_000, "T1", "clear", "dirty")]
    projection = run_at(events, 6_000)

    assert [d.code for d in projection.diagnostics] == ["prev_state_mismatch"]
    assert table(projection, "T1").state_since_ms == 0


def test_dirty_unoccupied_table_is_not_available() -> None:
    projection = run_at([state(0, "T1", "dirty")], 1_000)

    assert projection.counts.available == 0
    assert projection.counts.requiring_attention == 1
    assert projection.attention[0].kind == "dirty_without_incident"


def test_clear_table_with_open_incident_is_not_available() -> None:
    events = [
        state(0, "T1", "dirty"),
        cleaning("cleaning_opened", 1_000, "T1", "inc1"),
        state(2_000, "T1", "clear", "dirty"),
    ]
    projection = run_at(events, 3_000)

    assert table(projection, "T1").available is False
    assert projection.counts.clear == 1
    assert projection.counts.available == 0
    assert incident(projection, "inc1").status == "open"  # clear does not resolve


def test_location_issue_is_surfaced_only_from_upstream_events() -> None:
    issue = parse_event(
        {
            "event_id": "a_T1_1",
            "run_id": RUN,
            "camera_id": "hall",
            "ts_ms": 1_000,
            "type": "potential_location_issue",
            "table_id": "T1",
            "opportunity_count": 5,
            "selection_count": 0,
        }
    )
    with_issue = run_at([state(0, "T1", "clear"), issue], 2_000)
    without = run_at([state(0, "T1", "clear")], 2_000)

    assert table(with_issue, "T1").location_issue is not None
    assert table(without, "T1").location_issue is None


# --- Cleaning incidents ---------------------------------------------------------------------


def test_opening_creates_an_active_incident_immediately() -> None:
    events = [state(0, "T1", "dirty"), cleaning("cleaning_opened", 7_000, "T1", "inc1")]

    assert run_at(events, 6_999).incidents == []
    opened = incident(run_at(events, 7_000), "inc1")
    assert (opened.status, opened.active, opened.elapsed_since_open_ms) == ("open", True, 0)


def test_review_needed_ends_the_incident_with_a_visible_review() -> None:
    """Stage 8B: reoccupation before clearing ends the incident (producer semantics).
    It stays visible as a review record but no longer blocks the table, and a later
    resolution cannot turn it into a cleaning."""
    events = [
        state(0, "T1", "occupied"),
        state(1_000, "T1", "dirty", "occupied"),
        cleaning("cleaning_opened", 5_000, "T1", "inc1"),
        state(8_000, "T1", "occupied", "dirty"),
        cleaning("review_needed", 9_000, "T1", "inc1", reason="reoccupied_before_clearing"),
    ]
    review = incident(run_at(events, 12_000), "inc1")

    assert review.status == "review"
    assert review.active is False
    assert review.camera_verified is False
    assert review.review_status == "requested"
    assert review.review_requested_at_ms == 9_000
    assert review.ended_at_ms == 9_000
    assert review.elapsed_since_open_ms is None
    late = incident(
        run_at([*events, cleaning("cleaning_resolved", 20_000, "T1", "inc1")], 21_000), "inc1"
    )
    assert late.status == "review"
    assert late.resolved_at_ms is None
    assert late.alert_to_resolution_ms is None
    assert "event_after_review" in late.diagnostic_codes
    overview = run_at(events, 12_000)
    assert overview.attention[0].kind == "cleaning_review"
    t1 = next(t for t in overview.tables if t.table_id == "T1")
    assert t1.active_incident_id is None
    assert t1.current_state.value == "occupied"


def test_repeated_incident_events_do_not_duplicate_incidents() -> None:
    events = [
        cleaning("cleaning_opened", 1_000, "T1", "inc1"),
        cleaning("cleaning_opened", 2_000, "T1", "inc1", event_id="o_again"),
        cleaning("cleaning_resolved", 3_000, "T1", "inc1"),
        cleaning("cleaning_resolved", 4_000, "T1", "inc1", event_id="r_again"),
    ]
    projection = run_at(events, 5_000)

    assert len(projection.incidents) == 1
    found = incident(projection, "inc1")
    assert (found.opened_at_ms, found.resolved_at_ms) == (1_000, 3_000)
    assert "repeated_opening_event" in found.diagnostic_codes
    assert "event_after_resolution" in found.diagnostic_codes


def test_multiple_historical_incidents_per_table() -> None:
    events = [
        cleaning("cleaning_opened", 1_000, "T1", "incA", duration_ms=0),
        cleaning("cleaning_resolved", 4_000, "T1", "incA"),
        cleaning("cleaning_opened", 10_000, "T1", "incB"),
        cleaning("cleaning_resolved", 16_000, "T1", "incB"),
        cleaning("cleaning_opened", 20_000, "T1", "incC"),
    ]
    projection = run_at(events, 25_000)
    performance = projection.performance

    assert [i.incident_id for i in projection.incidents] == ["incA", "incB", "incC"]
    assert (performance.resolved_incidents, performance.active_incidents) == (2, 1)
    assert performance.alert_to_resolution.count == 2
    assert performance.alert_to_resolution.mean_ms == 4_500.0
    assert performance.alert_to_resolution.median_ms == 4_500.0
    assert performance.alert_to_resolution.max_ms == 6_000
    assert performance.oldest_active_incident is not None
    assert performance.oldest_active_incident.incident_id == "incC"
    assert performance.oldest_active_incident.elapsed_since_open_ms == 5_000


def test_open_incidents_are_not_zero_duration_resolutions() -> None:
    projection = run_at([cleaning("cleaning_opened", 1_000, "T1", "inc1")], 9_000)

    assert projection.performance.alert_to_resolution.count == 0
    assert projection.performance.alert_to_resolution.mean_ms is None
    assert incident(projection, "inc1").alert_to_resolution_ms is None


def test_missing_opening_evidence_is_reported() -> None:
    projection = run_at([cleaning("cleaning_resolved", 3_000, "T1", "inc1")], 5_000)
    found = incident(projection, "inc1")

    assert found.status == "resolved"
    assert found.opened_at_ms is None
    assert found.alert_to_resolution_ms is None
    assert "missing_opening_event" in found.diagnostic_codes
    assert projection.performance.incidents_missing_opening == 1
    assert projection.performance.opened_incidents == 0


def test_missing_resolution_keeps_the_incident_active() -> None:
    events = [
        state(0, "T1", "dirty"),
        cleaning("cleaning_opened", 1_000, "T1", "inc1"),
        state(2_000, "T1", "unknown", "dirty"),  # unknown never resolves
    ]
    found = incident(run_at(events, 60_000), "inc1")

    assert found.status == "open"
    assert found.elapsed_since_open_ms == 59_000


def test_matching_producer_durations_raise_no_diagnostic() -> None:
    events = [
        state(0, "T1", "occupied"),
        state(10_000, "T1", "dirty", "occupied"),
        cleaning("cleaning_opened", 40_000, "T1", "inc1", duration_ms=30_000),
        cleaning("cleaning_resolved", 50_000, "T1", "inc1", duration_ms=40_000),
    ]
    found = incident(run_at(events, 60_000), "inc1")

    assert found.diagnostic_codes == []
    assert found.dirty_to_open_ms == 30_000


def test_dirty_start_at_first_observation_is_not_compared_with_producer() -> None:
    events = [
        state(10_000, "T1", "dirty"),
        cleaning("cleaning_opened", 40_000, "T1", "inc1", duration_ms=60_000),
    ]
    found = incident(run_at(events, 45_000), "inc1")

    assert found.dirty_start_observed is False
    assert found.dirty_to_open_ms == 30_000  # a lower bound
    assert found.diagnostic_codes == []
    assert found.time_since_dirty_ms == 35_000


def test_incident_status_filter_keeps_performance_over_all_incidents() -> None:
    events = [
        cleaning("cleaning_opened", 1_000, "T1", "incA"),
        cleaning("cleaning_resolved", 4_000, "T1", "incA"),
        cleaning("cleaning_opened", 10_000, "T2", "incB"),
    ]
    response = incidents_response(run_at(events, 20_000), ["open"])

    assert [i.incident_id for i in response.incidents] == ["incB"]
    assert response.performance.incidents_total == 2


# --- Visitors --------------------------------------------------------------------------------


def test_entries_exits_gates_and_cashier_interactions() -> None:
    events = [
        visitor("entered", 1_000, "G421-1", "door_a"),
        visitor("entered", 2_000, "G421-2", "door_b"),
        visitor("cashier_visited", 3_000, "G421-1", "counter"),
        visitor("cashier_visited", 8_000, "G421-1", "counter"),
        visitor("exited", 9_000, "G421-1", "door_a"),
        visitor("track_lost", 9_500, "G421-2"),
    ]
    metrics = run_at(events, 10_000).visitors[0]

    assert (metrics.entries, metrics.exits, metrics.entries_minus_exits) == (2, 1, 1)
    assert metrics.cashier_visit_events == 2
    assert metrics.tracks_with_cashier_visit == 1
    assert metrics.track_lost_events == 1
    assert [(g.zone_id, g.entries, g.exits) for g in metrics.gates] == [
        ("door_a", 1, 1),
        ("door_b", 1, 0),
    ]


def test_track_loss_is_never_an_exit() -> None:
    metrics = run_at([visitor("track_lost", 1_000, "G421-5")], 2_000).visitors[0]

    assert metrics.exits == 0
    assert metrics.track_lost_events == 1


def test_g420_and_g421_are_never_combined() -> None:
    events = [
        visitor("entered", 1_000, "G421-1", "glass_right", camera="G421"),
        visitor("entered", 1_000, "G420-1", "door", camera="G420"),
        visitor("entered", 2_000, "G420-2", "door", camera="G420"),
    ]
    response = visitors_response(run_at(events, 5_000))

    assert [(c.camera_id, c.entries) for c in response.cameras] == [("G420", 2), ("G421", 1)]
    assert not hasattr(response, "total_entries")


def test_journey_metrics_are_unavailable_not_zero() -> None:
    response = visitors_response(run_at([], 0))
    metrics = {m.metric: m for m in response.unavailable_metrics}

    assert {"queue_waiting_duration", "completed_visitor_journey_duration"} <= set(metrics)
    assert all(m.value is None and m.reason for m in metrics.values())


def test_overview_lists_cameras_and_attention() -> None:
    events = [state(0, "T1", "dirty"), cleaning("cleaning_opened", 2_000, "T1", "inc1")]
    overview = overview_response(run_at(events, 5_000), run_status="created", cameras=["hall"])

    assert overview.available_cameras == ["hall"]
    assert overview.attention[0].kind == "cleaning_open"
    assert overview.attention[0].message == "Table T1: cleaning requested 3 s ago"


# --- Inventory metadata ----------------------------------------------------------------------


def test_run_inventory_is_parsed_and_invalid_entries_are_dropped() -> None:
    metadata = {
        "camera_inventory": {
            "hall": {"source": "x.json", "tables": [{"table_id": "T1", "seat_count": 4}]},
            "bad": {"tables": [{"table_id": "T1", "seat_count": "four"}]},
        }
    }
    inventories, diagnostics = parse_run_inventory(metadata)

    assert list(inventories) == ["hall"]
    assert inventories["hall"].tables[0].seat_count == 4
    assert [(d.code, d.camera_id) for d in diagnostics] == [("invalid_camera_inventory", "bad")]


def test_run_without_inventory_metadata() -> None:
    assert parse_run_inventory({"source": "x"}) == ({}, [])
