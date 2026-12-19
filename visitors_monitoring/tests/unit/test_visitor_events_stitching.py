"""Stage 4B.1: conservative tracklet stitching and the region doorway mode (synthetic).

Synthetic camera: counting door threshold y=0.30 (x 0.40-0.60), interior y=0.38,
outside above. Timeline values mirror the G421 calibration findings.
"""

import json
from pathlib import Path
from typing import Any

from delever_visitors.domain.events import EnteredEvent, ExitedEvent
from delever_visitors.vision.visitor_events.config import CameraConfig, load_camera_config
from delever_visitors.vision.visitor_events.export import process_tracking_file
from delever_visitors.vision.visitor_events.stitching import stitch
from delever_visitors.vision.visitor_events.synthetic import Scene, run_engine

FIXTURE = Path(__file__).parents[1] / "fixtures" / "visitor_events" / "synthetic_camera.json"
BASE = load_camera_config(FIXTURE)


def config(**changes: Any) -> CameraConfig:
    data: dict[str, Any] = json.loads(FIXTURE.read_text(encoding="utf-8"))
    for key, value in changes.items():
        if key == "crossing":
            data.setdefault("thresholds", {})["crossing"] = value
        elif key == "reliability":
            data.setdefault("thresholds", {})["reliability"] = value
        else:
            data[key] = value
    return CameraConfig.model_validate(data)


STITCH = {"max_gap_ms": 500}
REGIONS = {"mode": "regions", "lateral_margin": 0.0}


def fragmented_entry() -> Scene:
    # One person, two tracker IDs: A approaches outside and reaches the doorway,
    # B starts 300 ms later in the doorway and walks in (G421 E4/E5 pattern).
    scene = Scene()
    scene.add("SYN1-1", [(2000, 0.5, 0.24), (4000, 0.5, 0.24), (5000, 0.5, 0.33)])
    scene.add("SYN1-2", [(5300, 0.5, 0.345), (6500, 0.5, 0.55), (9000, 0.5, 0.6)])
    return scene


def entries(batch: Any) -> list[EnteredEvent]:
    return [e for e in batch.events if isinstance(e, EnteredEvent)]


def test_defaults_keep_the_baseline() -> None:
    assert BASE.stitching is None
    assert BASE.thresholds.crossing.mode == "two_line"
    assert BASE.thresholds.reliability.occluder_overlap is None


def test_fragmented_entry_is_uncertain_without_stitching() -> None:
    batch, _ = run_engine(BASE, fragmented_entry().records(end_ms=10_000))

    assert entries(batch) == []
    assert all(c.status == "uncertain" for c in batch.crossings)


def test_stitching_recovers_a_fragmented_door_entry() -> None:
    cfg = config(stitching=STITCH)
    records = fragmented_entry().records(end_ms=10_000)
    result = stitch(records, cfg, cfg.stitching, run_id="r")  # type: ignore[arg-type]

    accepted = [a for a in result.associations if a.decision == "accepted"]
    assert [(a.from_track, a.to_track) for a in accepted] == [("SYN1-1", "SYN1-2")]
    assert result.journeys == {"JSYN1-1": ["SYN1-1", "SYN1-2"]}
    batch, _ = run_engine(cfg, result.records)
    (event,) = entries(batch)
    assert event.track_id == "JSYN1-1"


def test_gap_longer_than_limit_is_never_linked() -> None:
    scene = Scene()
    scene.add("SYN1-1", [(2000, 0.5, 0.24), (5000, 0.5, 0.33)])
    scene.add("SYN1-2", [(6000, 0.5, 0.345), (9000, 0.5, 0.6)])  # 1 s gap
    cfg = config(stitching=STITCH)
    result = stitch(scene.records(end_ms=10_000), cfg, cfg.stitching, run_id="r")  # type: ignore[arg-type]

    assert result.journeys == {}


def test_temporal_overlap_is_never_linked() -> None:
    scene = Scene()
    scene.add("SYN1-1", [(2000, 0.5, 0.24), (5000, 0.5, 0.33)])
    scene.add("SYN1-2", [(4800, 0.5, 0.345), (9000, 0.5, 0.6)])
    cfg = config(stitching=STITCH)
    result = stitch(scene.records(end_ms=10_000), cfg, cfg.stitching, run_id="r")  # type: ignore[arg-type]

    assert result.journeys == {}


def test_competing_candidates_are_rejected_as_ambiguous() -> None:
    scene = Scene()
    scene.add("SYN1-1", [(2000, 0.5, 0.24), (5000, 0.5, 0.33)])
    # Two separate people (boxes do not overlap) start equally close to A's end.
    scene.add("SYN1-2", [(5300, 0.46, 0.345), (9000, 0.42, 0.6)])
    scene.add("SYN1-3", [(5300, 0.54, 0.345), (9000, 0.58, 0.6)])
    cfg = config(stitching=STITCH)
    result = stitch(scene.records(end_ms=10_000), cfg, cfg.stitching, run_id="r")  # type: ignore[arg-type]

    assert result.journeys == {}
    reasons = {a.reason for a in result.associations}
    assert "ambiguous" in reasons


def test_unstable_box_at_the_end_is_not_evidence() -> None:
    # Regression (G421-10 -> G421-34 at 22.4 s): A's box slid between people,
    # its height halving in the last second.
    # A's box halves in its last 0.6 s and slides onto a smaller (farther) person
    # whose size matches B: sizes agree at the junction, the end is unstable.
    scene = fragmented_entry()
    scene.tracks[0].box_height = 0.3
    scene.tracks[0].height_overrides = [(4400, 5000, 0.15)]
    scene.tracks[1].box_height = 0.15
    cfg = config(stitching=STITCH)
    result = stitch(scene.records(end_ms=10_000), cfg, cfg.stitching, run_id="r")  # type: ignore[arg-type]

    assert result.journeys == {}
    assert {a.reason for a in result.associations} >= {"a_end_box_unstable"}


def test_links_away_from_doorways_are_out_of_scope() -> None:
    # Regression (G421 review: 4 of 11 links in crowded seating areas were wrong).
    scene = Scene()
    scene.add("SYN1-1", [(0, 0.70, 0.80), (3000, 0.72, 0.82)])
    scene.add("SYN1-2", [(3300, 0.725, 0.825), (8000, 0.75, 0.85)])
    records = scene.records(end_ms=8000)
    scoped = config(stitching=STITCH)
    anywhere = config(stitching={**STITCH, "scope": "anywhere"})

    assert stitch(records, scoped, scoped.stitching, run_id="r").journeys == {}  # type: ignore[arg-type]
    assert stitch(records, anywhere, anywhere.stitching, run_id="r").journeys  # type: ignore[arg-type]


def test_stitched_records_never_duplicate_a_journey_in_a_frame() -> None:
    cfg = config(stitching=STITCH)
    result = stitch(fragmented_entry().records(end_ms=10_000), cfg, cfg.stitching, run_id="r")  # type: ignore[arg-type]
    for record in result.records:
        ids = [o.track_id for o in record.tracks]
        assert len(ids) == len(set(ids))


def test_process_writes_association_provenance(tmp_path: Path) -> None:
    cfg = config(stitching=STITCH)
    tracks = tmp_path / "tracks" / "trk" / "SYN1.jsonl"
    tracks.parent.mkdir(parents=True)
    tracks.write_text(
        "".join(r.model_dump_json() + "\n" for r in fragmented_entry().records(end_ms=10_000)),
        encoding="utf-8",
    )
    result = process_tracking_file(
        tracks_path=tracks,
        config=cfg,
        config_path=None,
        run_id="stitch_run",
        output_root=tmp_path / "out",
        allow_unverified_input=True,
    )
    lines = (result.directory / "associations.jsonl").read_text().splitlines()
    assert any('"decision":"accepted"' in line for line in lines)
    stitching = result.report["stitching"]
    assert isinstance(stitching, dict)
    assert stitching["journeys"] == {"JSYN1-1": ["SYN1-1", "SYN1-2"]}


# --- Region doorway mode ------------------------------------------------------------------


def sideways_exit() -> Scene:
    # Regression (G421 X2 at 48.5 s): from the room, along the inside of the glass
    # within the doorway band, then out through the door; never crosses the
    # interior line inside the door span.
    scene = Scene()
    scene.add(
        "SYN1-1",
        [
            (0, 0.25, 0.50),
            (3000, 0.38, 0.34),
            (5000, 0.48, 0.34),
            (5600, 0.50, 0.26),
            (9000, 0.50, 0.25),
        ],
    )
    return scene


def test_sideways_exit_needs_the_region_mode() -> None:
    records = sideways_exit().records(end_ms=9000)
    two_line, _ = run_engine(BASE, records)
    regions, _ = run_engine(config(crossing=REGIONS), records)

    assert not [e for e in two_line.events if isinstance(e, ExitedEvent)]
    (exit_event,) = [e for e in regions.events if isinstance(e, ExitedEvent)]
    assert 5300 <= exit_event.ts_ms <= 5800


def test_regions_brief_excursion_past_the_door_is_nothing() -> None:
    # Regression (G420-9 at 37.3-38.7 s): leaning on a closed door, 0.4 s past it.
    scene = Scene()
    scene.add(
        "SYN1-1",
        [
            (0, 0.5, 0.55),
            (2000, 0.5, 0.32),
            (4000, 0.5, 0.32),
            (4100, 0.5, 0.28),
            (4500, 0.5, 0.28),
            (4600, 0.5, 0.32),
            (6000, 0.5, 0.55),
            (8000, 0.5, 0.55),
        ],
    )
    batch, _ = run_engine(config(crossing=REGIONS), scene.records(end_ms=8000))

    assert [c for c in batch.crossings if c.status == "confirmed"] == []


def test_regions_first_seen_inside_doorway_is_never_an_entry() -> None:
    scene = Scene()
    scene.add("SYN1-1", [(3000, 0.5, 0.34), (5000, 0.5, 0.6), (8000, 0.5, 0.6)])
    batch, _ = run_engine(config(crossing=REGIONS), scene.records(end_ms=8000))

    assert entries(batch) == []


def test_regions_beside_the_door_end_is_not_outside() -> None:
    # Regression (G421-74 at 72.8 s): staff mopping in the corner where the wall
    # meets the door; floor point past the door end, on the outside of its line.
    scene = Scene()
    scene.add(
        "SYN1-1",
        [
            (0, 0.70, 0.50),
            (2000, 0.64, 0.34),
            (2500, 0.64, 0.27),
            (5000, 0.64, 0.27),
            (6000, 0.70, 0.50),
            (8000, 0.70, 0.50),
        ],
    )
    batch, _ = run_engine(config(crossing=REGIONS), scene.records(end_ms=8000))

    assert [c for c in batch.crossings if c.status == "confirmed"] == []


def test_regions_normal_entry_and_exit() -> None:
    scene = Scene()
    scene.add(
        "SYN1-1",
        [
            (2000, 0.5, 0.24),
            (4000, 0.5, 0.24),
            (5500, 0.5, 0.55),
            (12_000, 0.5, 0.55),
            (13_500, 0.5, 0.24),
            (16_000, 0.5, 0.24),
        ],
    )
    batch, _ = run_engine(config(crossing=REGIONS), scene.records(end_ms=16_000))

    assert len(entries(batch)) == 1
    assert len([e for e in batch.events if isinstance(e, ExitedEvent)]) == 1
    assert batch.sessions[0].complete


def test_person_occluder_blocks_only_doorway_evidence() -> None:
    # Regression (G420 group pressed against the closed doors): the person behind
    # gets a raised box bottom "past" the door while someone stands in front.
    scene = Scene()
    scene.add(
        "SYN1-1",
        [
            (0, 0.5, 0.55),
            (2000, 0.5, 0.31),
            (3000, 0.5, 0.31),
            (3200, 0.5, 0.27),
            (6000, 0.5, 0.27),
        ],
    )
    scene.add("SYN1-2", [(0, 0.5, 0.40), (6000, 0.5, 0.40)])  # in front, covers the legs
    records = scene.records(end_ms=6000)
    without, _ = run_engine(config(crossing=REGIONS), records)
    with_rule, engine = run_engine(
        config(crossing=REGIONS, reliability={"occluder_overlap": 0.25}), records
    )

    assert [c for c in without.crossings if c.status == "confirmed"]
    assert [c for c in with_rule.crossings if c.status == "confirmed"] == []
    assert engine.stats.door_evidence_occluded > 0
    assert with_rule.spatial  # positions still feed density and zones
