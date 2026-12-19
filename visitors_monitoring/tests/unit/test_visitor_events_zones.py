"""Stage 4B zone visits, queue heuristic, counter interactions and journeys (synthetic).

Synthetic zones: counter x 0.05-0.28 / y 0.50-0.70 (min dwell 3 s), queue
x 0.28-0.55 / y 0.52-0.72, coffee x 0.65-0.80 / y 0.42-0.58, seating x 0.55-0.95
/ y 0.75-0.95, lounge inside seating, sign (occlusion) x 0.10-0.30 / y 0.80-0.95.
"""

import json
from pathlib import Path

from delever_visitors.domain.events import CashierVisitedEvent, EnteredEvent
from delever_visitors.vision.visitor_events.config import CameraConfig, load_camera_config
from delever_visitors.vision.visitor_events.engine import EngineBatch, VisitorEventEngine
from delever_visitors.vision.visitor_events.records import ZoneInteractionRecord
from delever_visitors.vision.visitor_events.synthetic import Scene, run_engine

FIXTURE = Path(__file__).parents[1] / "fixtures" / "visitor_events" / "synthetic_camera.json"
CONFIG = load_camera_config(FIXTURE)

LOBBY = (0.5, 0.45)
QUEUE = (0.45, 0.62)  # in the queue area, 0.17 from the counter: not linked alone
QUEUE_NEAR = (0.38, 0.62)  # 0.10 from the counter: linked to it (max_chain_gap 0.15)
COUNTER = (0.18, 0.60)
COFFEE = (0.72, 0.50)
SEAT = (0.65, 0.85)
OUTSIDE = (0.5, 0.24)


def run(scene: Scene, end_ms: int) -> tuple[EngineBatch, VisitorEventEngine]:
    return run_engine(CONFIG, scene.records(end_ms=end_ms))


def zone(batch: EngineBatch, zone_id: str) -> list[ZoneInteractionRecord]:
    return [i for i in batch.interactions if i.zone_id == zone_id]


def cashier(batch: EngineBatch) -> list[CashierVisitedEvent]:
    return [e for e in batch.events if isinstance(e, CashierVisitedEvent)]


# --- Zone visits -------------------------------------------------------------------------


def test_stable_zone_entry_and_exit() -> None:
    scene = Scene()
    scene.add(
        "SYN1-1", [(0, *LOBBY), (2000, *COFFEE), (8000, *COFFEE), (9000, *LOBBY), (12_000, *LOBBY)]
    )
    batch, _ = run(scene, 12_000)

    (visit,) = zone(batch, "coffee")
    assert visit.complete
    assert visit.end_reason == "left_zone"
    assert 1000 <= visit.start_ts_ms <= 1700
    assert 8000 <= visit.end_ts_ms <= 8800
    assert visit.dwell_ms == visit.end_ts_ms - visit.start_ts_ms
    assert visit.quality == "good"
    (session,) = batch.sessions
    assert session.coffee_interaction
    assert [h.zone_id for h in session.zone_history] == ["coffee"]


def test_short_transient_passage_creates_no_interaction() -> None:
    scene = Scene()
    scene.add("SYN1-1", [(0, 0.58, 0.50), (1000, 0.88, 0.50), (6000, 0.88, 0.50)])
    batch, engine = run(scene, 6000)

    assert zone(batch, "coffee") == []
    assert engine.stats.transient_zone_visits >= 1


def test_boundary_oscillation_is_one_interaction() -> None:
    scene = Scene()
    scene.add(
        "SYN1-1",
        [(0, 0.79, 0.50), (10_000, 0.79, 0.50), (11_000, *LOBBY), (14_000, *LOBBY)],
        jitter=0.015,
        seed=7,
    )
    batch, _ = run(scene, 14_000)

    visits = zone(batch, "coffee")
    assert len(visits) == 1
    assert visits[0].dwell_ms >= 9000


def test_overlapping_zones_are_tracked_independently() -> None:
    scene = Scene()
    scene.add("SYN1-1", [(0, 0.88, 0.88), (8000, 0.88, 0.88)])
    batch, _ = run(scene, 8000)

    (seat,) = zone(batch, "seating")
    (lounge,) = zone(batch, "lounge")
    assert seat.start_ts_ms == lounge.start_ts_ms
    assert seat.end_reason == lounge.end_reason == "recording_ended"
    assert not seat.complete
    assert batch.sessions[0].seating_interaction


def test_missing_observations_end_the_visit_without_accumulating_dwell() -> None:
    scene = Scene()
    scene.add(
        "SYN1-1",
        [(0, *COFFEE), (12_000, *COFFEE), (13_000, *LOBBY), (15_000, *LOBBY)],
        gaps=[(4000, 7000)],
    )
    batch, engine = run(scene, 15_000)

    first, second = zone(batch, "coffee")
    assert first.end_reason == "unobserved"
    assert not first.complete
    assert first.end_ts_ms < 4000
    assert second.start_ts_ms > 7000
    assert second.complete
    # The 3 s gap adds no dwell: the two stays sum to less than the span minus the gap.
    assert first.dwell_ms + second.dwell_ms <= second.end_ts_ms - first.start_ts_ms - 3000
    assert engine.stats.zone_visits_ended_by_gap == 1
    assert batch.sessions[0].max_reliable_gap_ms > 3000


def test_irregular_frame_intervals_use_real_timestamps() -> None:
    scene = Scene()
    scene.add("SYN1-1", [(0, *COFFEE), (9000, *COFFEE), (10_000, *LOBBY), (12_000, *LOBBY)])
    regular = scene.records(end_ms=12_000, step_ms=100)
    irregular_ts = sorted({0, *range(0, 12_001, 70), *range(0, 12_001, 230)})
    irregular = scene.records(end_ms=12_000, timestamps=irregular_ts)
    batch_a, _ = run_engine(CONFIG, regular)
    batch_b, _ = run_engine(CONFIG, irregular)

    (a,) = zone(batch_a, "coffee")
    (b,) = zone(batch_b, "coffee")
    assert abs(a.dwell_ms - b.dwell_ms) <= 250
    weight_a = sum(s.weight_ms for s in batch_a.spatial)
    weight_b = sum(s.weight_ms for s in batch_b.spatial)
    assert abs(weight_a - weight_b) <= 250  # no double counting at a higher rate


def test_occluded_floor_contact_creates_no_transitions() -> None:
    scene = Scene()
    scene.add("SYN1-1", [(0, 0.2, 0.88), (8000, 0.2, 0.88)])  # stands behind the sign
    batch, engine = run(scene, 8000)

    assert batch.interactions == []
    assert batch.spatial == []
    assert engine.stats.unreliable_occluded > 0
    assert batch.sessions == []  # no reliable position ever


def test_truncated_box_at_image_edge_is_unreliable() -> None:
    scene = Scene()
    scene.add("SYN1-1", [(0, 0.5, 0.999), (5000, 0.6, 0.999)])
    batch, engine = run(scene, 5000)

    assert engine.stats.unreliable_clipped > 0
    assert batch.spatial == []


def test_partial_box_jump_does_not_create_a_door_exit() -> None:
    # A box switching to an upper-body box moves the bottom-centre across both
    # door lines for 300 ms; the height check marks it unstable.
    scene = Scene()
    scene.add(
        "SYN1-1",
        [
            (0, *LOBBY),
            (3000, *LOBBY),
            (3001, 0.5, 0.25),
            (3300, 0.5, 0.25),
            (3301, *LOBBY),
            (8000, *LOBBY),
        ],
        height_overrides=[(3001, 3300, 0.07)],
    )
    batch, engine = run(scene, 8000)

    assert engine.stats.unreliable_unstable > 0
    assert batch.crossings == []


# --- Queue -------------------------------------------------------------------------------


def test_stationary_waiting_customer_reaches_counter() -> None:
    scene = Scene()
    scene.add(
        "SYN1-1",
        [
            (0, *QUEUE_NEAR),
            (12_000, *QUEUE_NEAR),
            (13_000, *COUNTER),
            (19_000, *COUNTER),
            (21_000, *SEAT),
            (25_000, *SEAT),
        ],
    )
    batch, engine = run(scene, 25_000)

    (queue,) = zone(batch, "queue")
    assert queue.queue_status == "waiting"
    assert queue.queue_outcome == "reached_service"
    assert queue.complete
    assert len(cashier(batch)) == 1
    assert engine.metrics.queue_peak_waiting["queue"] == 1
    assert engine.metrics.queue_outcomes["waiting:reached_service"] == 1
    session = batch.sessions[0]
    assert session.queue_interaction == "waiting"
    assert session.counter_interaction
    assert session.journey == "present_at_start>queue>counter>seating>recording_ended"


def test_slowly_advancing_queue_counts_as_waiting() -> None:
    scene = Scene()
    scene.add(
        "SYN1-1",
        [
            (0, 0.54, 0.62),
            (20_000, 0.30, 0.62),
            (21_000, *COUNTER),
            (26_000, *COUNTER),
            (28_000, *LOBBY),
            (30_000, *LOBBY),
        ],
    )
    batch, _ = run(scene, 30_000)

    (queue,) = zone(batch, "queue")
    assert queue.queue_status == "waiting"
    assert queue.queue_outcome == "reached_service"
    assert queue.progress_toward_counter is not None
    assert queue.progress_toward_counter > 0.15


def test_passerby_crossing_the_queue_is_not_waiting() -> None:
    scene = Scene()
    scene.add("SYN1-1", [(0, 0.40, 0.45), (3500, 0.40, 0.80), (6000, 0.40, 0.80)])
    batch, engine = run(scene, 6000)

    assert all(i.queue_status != "waiting" for i in zone(batch, "queue"))
    assert engine.metrics.queue_peak_waiting["queue"] == 0
    assert batch.sessions[0].queue_interaction != "waiting"


def test_two_people_waiting_give_queue_length_two() -> None:
    scene = Scene()
    scene.add("SYN1-1", [(0, 0.35, 0.60), (15_000, 0.35, 0.60)])
    # 0.19 from the counter, linked through SYN1-1 (0.12 away).
    scene.add("SYN1-2", [(0, 0.47, 0.62), (15_000, 0.47, 0.62)])
    batch, engine = run(scene, 15_000)

    assert engine.metrics.queue_peak_waiting["queue"] == 2
    assert max(s.waiting for s in batch.queue_samples) == 2
    ts = [s.ts_ms for s in batch.queue_samples]
    assert ts == sorted(ts)
    assert 15 <= len(ts) <= 17  # one sample per second of recording time


def test_direct_counter_interaction_without_queueing() -> None:
    scene = Scene()
    scene.add(
        "SYN1-1",
        [
            (0, 0.60, 0.45),
            (2000, 0.15, 0.45),
            (2500, *COUNTER),
            (8000, *COUNTER),
            (9000, 0.15, 0.45),
            (12_000, 0.15, 0.45),
        ],
    )
    batch, _ = run(scene, 12_000)

    assert zone(batch, "queue") == []
    (counter,) = zone(batch, "counter")
    assert counter.complete
    assert len(cashier(batch)) == 1
    assert cashier(batch)[0].ts_ms == counter.start_ts_ms
    assert batch.sessions[0].queue_interaction is None


def test_counter_stay_shorter_than_min_dwell_is_not_an_interaction() -> None:
    scene = Scene()
    scene.add(
        "SYN1-1",
        [
            (0, 0.15, 0.45),
            (500, *COUNTER),
            (2500, *COUNTER),
            (3000, 0.15, 0.45),
            (6000, 0.15, 0.45),
        ],
    )
    batch, _ = run(scene, 6000)

    assert cashier(batch) == []
    assert not batch.sessions[0].counter_interaction


def test_leaving_queue_without_reaching_service() -> None:
    scene = Scene()
    scene.add("SYN1-1", [(0, *QUEUE_NEAR), (10_000, *QUEUE_NEAR), (12_000, *SEAT), (25_000, *SEAT)])
    batch, engine = run(scene, 25_000)

    (queue,) = zone(batch, "queue")
    assert queue.queue_status == "waiting"
    assert queue.queue_outcome == "left_queue_area"
    assert cashier(batch) == []
    assert engine.metrics.queue_outcomes["waiting:left_queue_area"] == 1


def test_stationary_person_not_linked_to_the_counter_is_not_waiting() -> None:
    # Regression (G421 calibration, man standing by the entrance inside the broad
    # queue polygon at 31.7-56.8 s): presence and slowness alone are not waiting.
    scene = Scene()
    scene.add("SYN1-1", [(0, 0.53, 0.70), (20_000, 0.53, 0.70)])
    batch, engine = run(scene, 20_000)

    (queue,) = zone(batch, "queue")
    assert queue.queue_status == "candidate"
    assert queue.slow_ms == 0
    assert engine.metrics.queue_peak_waiting["queue"] == 0


def test_time_weighted_mean_queue_length() -> None:
    scene = Scene()
    scene.add("SYN1-1", [(0, 0.35, 0.60), (20_000, 0.35, 0.60)])
    _, engine = run(scene, 20_000)

    m = engine.metrics
    mean = m.queue_waiting_integral["queue"] / m.queue_observed_ms["queue"]
    # Waiting from about 5.6 s (enter 0.6 s + 5 s slow) to 20 s.
    assert 0.65 <= mean <= 0.75


def test_queue_outcome_unknown_when_recording_ends() -> None:
    scene = Scene()
    scene.add("SYN1-1", [(0, *QUEUE), (10_000, *QUEUE)])
    batch, _ = run(scene, 10_000)

    (queue,) = zone(batch, "queue")
    assert queue.queue_outcome == "unknown"
    assert queue.end_reason == "recording_ended"


# --- Journeys and metrics ----------------------------------------------------------------


def door_in(t0: int) -> list[tuple[int, float, float]]:
    return [(t0, *OUTSIDE), (t0 + 2000, *LOBBY)]


def door_out(t0: int) -> list[tuple[int, float, float]]:
    return [(t0, *LOBBY), (t0 + 2000, *OUTSIDE)]


def test_full_journey_entry_queue_counter_coffee_exit() -> None:
    scene = Scene()
    scene.add(
        "SYN1-1",
        [
            *door_in(2000),
            (5000, *QUEUE),
            (14_000, *QUEUE),
            (15_000, *COUNTER),
            (21_000, *COUNTER),
            (23_000, *COFFEE),
            (28_000, *COFFEE),
            *door_out(30_000),
            (33_000, *OUTSIDE),
        ],
    )
    batch, engine = run(scene, 34_000)

    (session,) = batch.sessions
    assert session.journey == "entry>queue>counter>coffee>exit"
    assert session.complete
    assert session.counter_interaction
    assert session.visit_outcome == "counter_interaction_observed"
    assert not session.potentially_unserved
    starts = [h.start_ts_ms for h in session.zone_history]
    assert starts == sorted(starts)
    assert engine.metrics.completed_assessable_with_counter == 1


def test_metric_denominators_exclude_incomplete_and_unreliable_visits() -> None:
    scene = Scene()
    # Completed with counter.
    scene.add(
        "SYN1-1",
        [
            *door_in(2000),
            (5000, *COUNTER),
            (11_000, *COUNTER),
            *door_out(13_000),
            (16_000, *OUTSIDE),
        ],
    )
    # Completed without counter (sits, leaves): potentially unserved.
    scene.add(
        "SYN1-2",
        [*door_in(2000), (6000, *SEAT), (14_000, *SEAT), *door_out(16_000), (19_000, *OUTSIDE)],
    )
    # Completed without counter but with a long unobserved gap: not assessable.
    scene.add(
        "SYN1-3",
        [
            (2000, 0.45, 0.24),
            (4000, 0.45, 0.45),
            (6000, 0.6, 0.5),
            (14_000, 0.6, 0.5),
            (16_000, 0.45, 0.45),
            (18_000, 0.45, 0.24),
            (20_000, 0.45, 0.24),
        ],
        gaps=[(7000, 10_000)],
    )
    # Entered, still inside at the end: incomplete.
    scene.add("SYN1-4", [(2000, 0.56, 0.24), (4000, 0.56, 0.45), (22_000, 0.62, 0.86)])
    batch, engine = run(scene, 22_000)

    m = engine.metrics
    assert m.entries_counted == 4
    assert m.exits_counted == 3
    assert m.completed_visits == 3
    assert m.completed_assessable == 2
    assert m.completed_assessable_with_counter == 1
    assert m.potentially_unserved == ["SYN1-2.s1"]
    assert m.incomplete_sessions == 1
    by_track = {s.track_id: s for s in batch.sessions}
    assert by_track["SYN1-2"].potentially_unserved
    assert by_track["SYN1-2"].visit_outcome == "no_counter_interaction_observed"
    assert by_track["SYN1-3"].observability == "insufficient"
    assert by_track["SYN1-3"].visit_outcome == "not_assessable"
    assert not by_track["SYN1-3"].potentially_unserved
    assert by_track["SYN1-4"].visit_outcome is None
    assert by_track["SYN1-4"].visit_duration_ms is None


def test_incomplete_visit_has_no_visit_duration() -> None:
    scene = Scene()
    scene.add("SYN1-1", [*door_in(2000), (8000, *COUNTER), (15_000, *COUNTER)])
    batch, _ = run(scene, 15_000)

    (session,) = batch.sessions
    assert session.end == "recording_ended"
    assert not session.complete
    assert session.visit_duration_ms is None
    assert session.counter_interaction
    assert session.journey == "entry>counter>recording_ended"


def test_fragmented_tracking_keeps_uncertain_sessions_apart() -> None:
    scene = Scene()
    scene.add("SYN1-1", [*door_in(2000), (6000, 0.40, 0.48)])  # lost inside
    scene.add(
        "SYN1-2",
        [
            (9000, 0.38, 0.48),
            (11_000, *COUNTER),
            (17_000, *COUNTER),
            *door_out(19_000),
            (22_000, *OUTSIDE),
        ],
    )
    batch, engine = run(scene, 22_000)

    first = next(s for s in batch.sessions if s.track_id == "SYN1-1")
    second = next(s for s in batch.sessions if s.track_id == "SYN1-2")
    assert first.end == "track_lost"
    assert second.origin == "appeared"
    assert second.end == "confirmed_exit"
    assert not first.complete
    assert not second.complete
    assert second.journey == "appeared>counter>exit"
    assert engine.metrics.completed_visits == 0  # never merged into one visit
    assert engine.metrics.counter_interactions == 1
    entries = [e for e in batch.events if isinstance(e, EnteredEvent)]
    assert len(entries) == 1


def test_customer_present_at_start_counter_then_recording_ends() -> None:
    scene = Scene()
    scene.add("SYN1-1", [(0, *COUNTER), (9000, *COUNTER)])
    batch, _ = run(scene, 9000)

    (session,) = batch.sessions
    assert session.origin == "present_at_start"
    assert session.journey == "present_at_start>counter>recording_ended"
    assert session.counter_interaction
    assert len(cashier(batch)) == 1


def test_spatial_observations_are_time_weighted() -> None:
    scene = Scene()
    scene.add("SYN1-1", [(0, *COFFEE), (10_000, *COFFEE)])
    batch, _ = run(scene, 10_000)

    total = sum(s.weight_ms for s in batch.spatial)
    assert 9800 <= total <= 10_000
    assert all(s.session_id == "SYN1-1.s1" for s in batch.spatial)
    assert all("coffee" in s.zones for s in batch.spatial)
    assert all(s.bin_end_ts_ms - s.bin_start_ts_ms == 1000 for s in batch.spatial)


def _bottom_counter_config(accept: bool) -> CameraConfig:
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    data["zones"] = [
        {
            "zone_id": "low_counter",
            "kind": "counter",
            "min_dwell_ms": 3000,
            "accept_clipped": accept,
            "polygon": [[0.40, 0.85], [0.70, 0.85], [0.70, 1.0], [0.40, 1.0]],
        }
    ]
    return CameraConfig.model_validate(data)


def test_clipped_boxes_count_only_for_zones_that_accept_them() -> None:
    # Customer at a counter along the bottom edge: feet out of frame (clipped box).
    scene = Scene()
    scene.add(
        "SYN1-1", [(0, 0.55, 0.999), (8000, 0.56, 0.999), (9000, 0.55, 0.80), (12_000, 0.55, 0.80)]
    )
    records = scene.records(end_ms=12_000)

    accepted, engine = run_engine(_bottom_counter_config(True), records)
    rejected, _ = run_engine(_bottom_counter_config(False), records)

    assert engine.stats.clipped_zone_evidence > 0
    (visit,) = [i for i in accepted.interactions if i.zone_id == "low_counter"]
    assert visit.dwell_ms >= 7000
    assert visit.quality == "degraded"
    assert len(cashier(accepted)) == 1
    assert cashier(rejected) == []
    assert accepted.crossings == []
    # Clipped positions never enter the density output.
    assert all(s.y < 0.99 for s in accepted.spatial)
