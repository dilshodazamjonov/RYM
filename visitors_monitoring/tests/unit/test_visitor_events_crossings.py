"""Stage 4B directional entry/exit counting on synthetic trajectories.

Synthetic camera (tests/fixtures/visitor_events/synthetic_camera.json): the
counting door's threshold is y=0.30 (x 0.40-0.60) and its interior line
y=0.38; outside is above (smaller y), the room below.
"""

import json
from pathlib import Path

from delever_visitors.domain.events import EnteredEvent, ExitedEvent, TrackLostEvent
from delever_visitors.vision.visitor_events.config import CameraConfig, load_camera_config
from delever_visitors.vision.visitor_events.engine import EngineBatch, VisitorEventEngine
from delever_visitors.vision.visitor_events.records import GateCrossingRecord
from delever_visitors.vision.visitor_events.synthetic import Scene, run_engine

FIXTURE = Path(__file__).parents[1] / "fixtures" / "visitor_events" / "synthetic_camera.json"
CONFIG = load_camera_config(FIXTURE)

OUTSIDE = (0.5, 0.24)
DOORWAY = (0.5, 0.34)
INSIDE = (0.5, 0.60)


def run(scene: Scene, end_ms: int) -> tuple[EngineBatch, VisitorEventEngine]:
    return run_engine(CONFIG, scene.records(end_ms=end_ms))


def crossings(batch: EngineBatch, direction: str, status: str) -> list[GateCrossingRecord]:
    return [c for c in batch.crossings if c.direction == direction and c.status == status]


def entered(batch: EngineBatch) -> list[EnteredEvent]:
    return [e for e in batch.events if isinstance(e, EnteredEvent)]


def exited(batch: EngineBatch) -> list[ExitedEvent]:
    return [e for e in batch.events if isinstance(e, ExitedEvent)]


def walk_in(t0: int) -> list[tuple[int, float, float]]:
    return [(t0, *OUTSIDE), (t0 + 2000, 0.5, 0.50), (t0 + 3000, *INSIDE)]


def test_normal_confirmed_entry() -> None:
    scene = Scene()
    scene.add("SYN1-1", [*walk_in(2000), (9000, *INSIDE)])
    batch, _ = run(scene, 10_000)

    events = entered(batch)
    assert len(events) == 1
    assert events[0].zone_id == "door"
    assert events[0].track_id == "SYN1-1"
    # Event time = first observation past the threshold band (y > 0.306).
    assert 2400 <= events[0].ts_ms <= 2600
    assert exited(batch) == []
    (session,) = batch.sessions
    assert session.origin == "confirmed_entry"
    assert session.end == "recording_ended"
    assert not session.complete
    assert session.visit_duration_ms is None


def test_normal_confirmed_exit_of_person_present_at_start() -> None:
    scene = Scene()
    scene.add("SYN1-1", [(0, *INSIDE), (3000, 0.5, 0.5), (5000, *OUTSIDE), (8000, *OUTSIDE)])
    batch, _ = run(scene, 9000)

    assert entered(batch) == []
    assert len(exited(batch)) == 1
    (session,) = batch.sessions
    assert session.origin == "present_at_start"
    assert session.end == "confirmed_exit"
    assert not session.complete  # no observed entry
    assert "present_at_start" in session.uncertainty_reasons


def test_entry_followed_by_exit_is_a_completed_visit() -> None:
    scene = Scene()
    scene.add(
        "SYN1-1",
        [*walk_in(2000), (12_000, *INSIDE), (13_000, 0.5, 0.5), (15_000, *OUTSIDE)],
    )
    batch, _ = run(scene, 16_000)

    assert len(entered(batch)) == 1
    assert len(exited(batch)) == 1
    (session,) = batch.sessions
    assert session.complete
    assert session.end == "confirmed_exit"
    assert session.entry_ts_ms is not None
    assert session.exit_ts_ms is not None
    assert session.visit_duration_ms == session.exit_ts_ms - session.entry_ts_ms
    assert 11_000 <= session.visit_duration_ms <= 12_500


def test_genuine_reentry_after_confirmed_exit_starts_new_session() -> None:
    scene = Scene()
    scene.add(
        "SYN1-1",
        [
            *walk_in(2000),
            (8000, *INSIDE),
            (10_000, *OUTSIDE),
            (13_000, *OUTSIDE),
            (15_000, 0.5, 0.5),
            (16_000, *INSIDE),
            (20_000, *INSIDE),
        ],
    )
    batch, _ = run(scene, 21_000)

    assert len(entered(batch)) == 2
    assert len(exited(batch)) == 1
    assert [s.session_id for s in batch.sessions] == ["SYN1-1.s1", "SYN1-1.s2"]
    first, second = batch.sessions
    assert first.complete
    assert second.origin == "confirmed_entry"
    assert second.end == "recording_ended"


def test_person_standing_near_door_outside_is_not_counted() -> None:
    scene = Scene()
    scene.add("SYN1-1", [(2000, 0.5, 0.285), (30_000, 0.5, 0.285)], jitter=0.012, seed=3)
    batch, _ = run(scene, 31_000)

    assert batch.crossings == []
    assert batch.events == []


def test_person_jittering_on_the_threshold_is_never_confirmed() -> None:
    scene = Scene()
    # Jitter (±0.03) well beyond the band, so sides really flip.
    scene.add("SYN1-1", [(2000, 0.5, 0.30), (30_000, 0.5, 0.30)], jitter=0.03, seed=5)
    batch, engine = run(scene, 31_000)

    assert crossings(batch, "entry", "confirmed") == []
    assert crossings(batch, "exit", "confirmed") == []
    assert batch.events == []
    # At most one doorway-origin candidate, never one per flip.
    assert len([c for c in batch.crossings if c.status == "uncertain"]) <= 1
    assert engine.gate_diagnostics.entry_turned_back + engine.gate_diagnostics.threshold_only > 0


def test_walking_parallel_to_the_doorway_is_not_a_crossing() -> None:
    scene = Scene()
    scene.add("SYN1-1", [(2000, 0.15, 0.27), (8000, 0.85, 0.27)])  # outside, along the door
    scene.add("SYN1-2", [(2000, 0.15, 0.34), (8000, 0.80, 0.34)])  # inside the doorway band
    batch, _ = run(scene, 9000)

    assert crossings(batch, "entry", "confirmed") == []
    assert crossings(batch, "exit", "confirmed") == []
    assert batch.events == []


def test_crossing_line_extension_beyond_endpoint_is_ignored() -> None:
    scene = Scene()
    # Walks "in" at x=0.70, beyond the door's right end (0.60 + tolerance 0.01).
    scene.add("SYN1-1", [(2000, 0.70, 0.24), (5000, 0.70, 0.60), (7000, 0.70, 0.60)])
    batch, _ = run(scene, 8000)

    assert batch.crossings == []


def test_turning_back_before_completing_entry() -> None:
    scene = Scene()
    scene.add("SYN1-1", [(2000, *OUTSIDE), (3500, *DOORWAY), (4500, *DOORWAY), (6000, *OUTSIDE)])
    batch, engine = run(scene, 8000)

    assert batch.crossings == []
    assert batch.events == []
    assert engine.gate_diagnostics.entry_turned_back == 1


def test_turning_back_before_completing_exit() -> None:
    scene = Scene()
    scene.add("SYN1-1", [(0, *INSIDE), (2000, *DOORWAY), (3000, *DOORWAY), (5000, *INSIDE)])
    batch, engine = run(scene, 7000)

    assert batch.crossings == []
    assert engine.gate_diagnostics.exit_turned_back == 1


def test_people_inside_at_recording_start_generate_no_entry() -> None:
    scene = Scene()
    scene.add("SYN1-1", [(0, 0.3, 0.6), (5000, 0.7, 0.8), (10_000, 0.4, 0.5)])
    scene.add("SYN1-2", [(0, 0.5, 0.45), (10_000, 0.6, 0.85)])
    batch, _ = run(scene, 11_000)

    assert batch.crossings == []
    assert {s.origin for s in batch.sessions} == {"present_at_start"}


def test_multiple_simultaneous_entries_are_all_counted() -> None:
    scene = Scene()
    for i, x in enumerate((0.44, 0.50, 0.56), start=1):
        scene.add(f"SYN1-{i}", [(2000, x, 0.24), (5000, x, 0.6), (7000, x, 0.6)])
    batch, _ = run(scene, 8000)

    events = entered(batch)
    assert len(events) == 3
    assert len({e.event_id for e in events}) == 3
    assert len({e.ts_ms for e in events}) == 1  # same instant, no global cooldown


def test_boundary_jitter_during_entry_counts_once() -> None:
    scene = Scene()
    scene.add(
        "SYN1-1",
        [
            (2000, *OUTSIDE),
            (3000, 0.5, 0.30),
            (5000, 0.5, 0.30),
            (6000, 0.5, 0.38),
            (8000, 0.5, 0.38),
            (9000, *INSIDE),
            (12_000, *INSIDE),
        ],
        jitter=0.008,
        seed=11,
    )
    batch, _ = run(scene, 13_000)

    assert len(entered(batch)) == 1
    assert exited(batch) == []


def test_short_missing_observations_still_confirm_entry() -> None:
    scene = Scene()
    scene.add("SYN1-1", [*walk_in(2000), (8000, *INSIDE)], gaps=[(2600, 3300)])
    batch, _ = run(scene, 9000)

    assert len(entered(batch)) == 1


def test_long_gap_across_the_doorway_gives_only_an_uncertain_candidate() -> None:
    scene = Scene()
    scene.add("SYN1-1", [*walk_in(2000), (8000, *INSIDE)], gaps=[(2300, 4400)])
    batch, engine = run(scene, 9000)

    assert entered(batch) == []
    (candidate,) = crossings(batch, "entry", "uncertain")
    assert candidate.reason == "observation_gap"
    assert not candidate.counted
    assert engine.metrics.entries_counted == 0


def test_track_expiration_is_not_a_departure() -> None:
    scene = Scene()
    scene.add("SYN1-1", [*walk_in(2000), (6000, *INSIDE)])  # vanishes inside at 6 s
    batch, engine = run(scene, 20_000)

    assert len(entered(batch)) == 1
    assert exited(batch) == []
    lost = [e for e in batch.events if isinstance(e, TrackLostEvent)]
    assert len(lost) == 1
    assert lost[0].ts_ms == 6000
    (session,) = batch.sessions
    assert session.end == "track_lost"
    assert not session.complete
    assert engine.stats.tracks_closed_lost == 1


def test_predicted_positions_never_establish_a_crossing() -> None:
    scene = Scene()
    scene.add(
        "SYN1-1",
        [(0, *INSIDE), (4000, *OUTSIDE), (6000, *OUTSIDE)],
        gaps=[(1000, 4500)],
        predicted_in_gaps=True,
    )
    batch, engine = run(scene, 7000)

    assert engine.stats.predicted_ignored > 0
    assert crossings(batch, "exit", "confirmed") == []
    assert exited(batch) == []
    assert all(c.status == "uncertain" for c in batch.crossings)


def test_first_seen_inside_doorway_is_an_uncertain_entry_candidate() -> None:
    scene = Scene()
    scene.add("SYN1-1", [(3000, *DOORWAY), (5000, *INSIDE), (8000, *INSIDE)])
    batch, engine = run(scene, 9000)

    assert entered(batch) == []
    (candidate,) = batch.crossings
    assert candidate.status == "uncertain"
    assert candidate.reason == "first_seen_in_doorway"
    (session,) = batch.sessions
    assert session.origin == "uncertain_entry"
    assert engine.metrics.uncertain_entries["first_seen_in_doorway"] == 1


def test_track_lost_in_doorway_while_leaving_is_an_uncertain_exit() -> None:
    scene = Scene()
    scene.add("SYN1-1", [*walk_in(1000), (8000, *INSIDE), (10_000, *DOORWAY)])
    batch, _ = run(scene, 20_000)

    assert exited(batch) == []
    (candidate,) = crossings(batch, "exit", "uncertain")
    assert candidate.reason == "track_ended_in_doorway"
    (session,) = batch.sessions
    assert session.end == "uncertain_exit"
    assert not session.complete


def test_tentative_evidence_counts_once_track_is_confirmed() -> None:
    scene = Scene()
    scene.add("SYN1-1", [*walk_in(2000), (8000, *INSIDE)])
    records = scene.records(end_ms=9000)
    first = next(r for r in records if r.tracks)
    assert first.tracks[0].status == "tentative"
    batch, engine = run_engine(CONFIG, records)

    assert engine.stats.tentative_promoted == 1
    assert len(entered(batch)) == 1


def test_never_confirmed_track_produces_nothing() -> None:
    scene = Scene()
    scene.add("SYN1-1", [(2000, *OUTSIDE), (2000, *OUTSIDE)])
    scene.add("SYN1-2", [(0, *INSIDE), (4000, *INSIDE)])  # keeps the recording going
    batch, engine = run(scene, 9000)

    assert all(s.track_id == "SYN1-2" for s in batch.sessions)
    assert engine.stats.tentative_discarded == 1


def test_non_counting_gate_records_crossing_without_event() -> None:
    scene = Scene()
    scene.add("SYN1-1", [(2000, 0.95, 0.47), (4000, 0.70, 0.47), (8000, 0.70, 0.47)])
    batch, engine = run(scene, 9000)

    (crossing,) = batch.crossings
    assert crossing.gate_id == "side_door"
    assert crossing.status == "confirmed"
    assert not crossing.counted
    assert crossing.event_id is None
    assert batch.events == [] or all(not isinstance(e, EnteredEvent) for e in batch.events)
    assert engine.metrics.entries_counted == 0
    assert engine.metrics.entries_confirmed_uncounted_gate == 1
    (session,) = batch.sessions
    assert session.origin == "confirmed_entry"
    assert not session.entry_counted


def _config_with(**crossing: float) -> CameraConfig:
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    data["thresholds"] = {"crossing": crossing}
    return CameraConfig.model_validate(data)


def _leaning_scene() -> Scene:
    # G420 calibration case G420-9 (37.3-38.7 s): a person waiting at a closed door,
    # partly hidden, whose box shrinks so the floor point moves 0.015 past the door
    # base, then steps back into the room.
    scene = Scene()
    scene.add(
        "SYN1-1",
        [
            (0, 0.5, 0.315),
            (4000, 0.5, 0.315),
            (4500, 0.5, 0.285),
            (6000, 0.5, 0.285),
            (6500, 0.5, 0.315),
            (7500, *INSIDE),
            (10_000, *INSIDE),
        ],
        height_overrides=[(4500, 6000, 0.16)],
    )
    return scene


def test_box_scaled_band_option_rejects_leaning_on_a_closed_door() -> None:
    config = _config_with(hysteresis_box_fraction=0.1)  # band = 10 % of 0.2 = 0.02
    batch, _ = run_engine(config, _leaning_scene().records(end_ms=10_000))

    assert entered(batch) == []
    assert crossings(batch, "entry", "confirmed") == []


def test_default_band_documents_the_known_leaning_false_entry() -> None:
    # Default band 0.006: the 0.015 excursion is a crossing. This is the documented
    # limitation; real crossings of similar depth exist, so the default stays.
    batch, _ = run(_leaning_scene(), 10_000)

    assert len(crossings(batch, "entry", "confirmed")) == 1
