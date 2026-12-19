"""Doorway-crop experiment: crop geometry and coordinate mapping (fakes only, no model)."""

import json
from pathlib import Path
from typing import Any

import pytest

from delever_visitors.domain.frame_observations import FrameDetection, FrameObservationRecord
from delever_visitors.domain.observations import BoundingBox, DetectionObservation
from delever_visitors.vision.experiments.doorway import (
    CropDetector,
    CropRegion,
    crop_from_gate,
    cut_by_crop,
    fuse_records,
    gate_points,
    inner_region,
    map_to_frame,
)

W, H = 1920, 1072


def box(x0: float, y0: float, x1: float, y1: float) -> BoundingBox:
    return BoundingBox(x_min=x0, y_min=y0, x_max=x1, y_max=y1)


def test_crop_from_gate_pads_and_clips_to_the_frame() -> None:
    points = [(0.653, 0.402), (0.809, 0.489), (0.601, 0.47), (0.773, 0.563)]

    region = crop_from_gate(points, pad_x=0.08, head_room=0.40, pad_bottom=0.15)

    assert region.x0 == pytest.approx(0.521)
    assert region.y0 == pytest.approx(0.002)
    assert region.x1 == pytest.approx(0.889)
    assert region.y1 == pytest.approx(0.713)
    clipped = crop_from_gate(points, pad_x=0.5, head_room=0.9, pad_bottom=0.9)
    assert (clipped.x0, clipped.y0, clipped.x1, clipped.y1) == pytest.approx((0.101, 0.0, 1.0, 1.0))


@pytest.mark.parametrize(
    "values", [(0.5, 0.1, 0.4, 0.2), (0.1, 0.1, 1.2, 0.5), (0.1, 0.5, 0.2, 0.5)]
)
def test_invalid_crops_are_rejected(values: tuple[float, float, float, float]) -> None:
    with pytest.raises(ValueError, match="crop"):
        CropRegion(*values)


def test_crop_pixels_round_outwards() -> None:
    assert CropRegion(0.521, 0.002, 0.889, 0.713).pixels(W, H) == (1000, 2, 1707, 765)
    assert CropRegion(0.0, 0.0, 1.0, 1.0).pixels(W, H) == (0, 0, W, H)


def test_mapping_round_trips_through_pixels() -> None:
    crop_px = (1000, 2, 1707, 765)
    cw, ch = 707, 763
    full = box(0.60, 0.20, 0.66, 0.48)  # a person in full-frame coordinates
    in_crop = box(
        (full.x_min * W - 1000) / cw,
        (full.y_min * H - 2) / ch,
        (full.x_max * W - 1000) / cw,
        (full.y_max * H - 2) / ch,
    )

    mapped = map_to_frame(in_crop, crop_px, W, H)

    for got, want in zip(
        (mapped.x_min, mapped.y_min, mapped.x_max, mapped.y_max),
        (full.x_min, full.y_min, full.x_max, full.y_max),
        strict=True,
    ):
        assert got == pytest.approx(want, abs=1e-12)


def test_the_whole_crop_maps_to_the_crop_bounds() -> None:
    mapped = map_to_frame(box(0.0, 0.0, 1.0, 1.0), (1000, 2, 1707, 765), W, H)

    assert (mapped.x_min * W, mapped.y_min * H) == pytest.approx((1000, 2))
    assert (mapped.x_max * W, mapped.y_max * H) == pytest.approx((1707, 765))


def test_only_inner_crop_edges_count_as_cut() -> None:
    inner = (1000, 2, 1707, 765)
    at_frame_edge = (0, 0, 800, H)  # left, top and bottom are frame edges

    assert cut_by_crop(box(0.0, 0.3, 0.1, 0.6), inner, W, H)  # left inner edge
    assert cut_by_crop(box(0.4, 0.3, 0.5, 1.0), inner, W, H)  # bottom inner edge
    assert not cut_by_crop(box(0.4, 0.3, 0.5, 0.9), inner, W, H)
    assert not cut_by_crop(box(0.0, 0.0, 0.1, 1.0), at_frame_edge, W, H)
    assert cut_by_crop(box(0.9, 0.3, 1.0, 0.6), at_frame_edge, W, H)  # right is inner


class FakeImage:
    """Shape and slicing of a BGR array; records the slice it was cut with."""

    def __init__(self, height: int, width: int) -> None:
        self.shape = (height, width, 3)
        self.cut: tuple[slice, slice] | None = None

    def __getitem__(self, key: tuple[slice, slice]) -> "FakeImage":
        rows, cols = key
        sub = FakeImage(rows.stop - rows.start, cols.stop - cols.start)
        sub.cut = key
        return sub


class FakeDetector:
    model_version = "fake@000000000000"

    def __init__(self, boxes: list[BoundingBox]) -> None:
        self.boxes = boxes
        self.seen: list[Any] = []

    def detect(
        self, frame: Any, *, camera_id: str, frame_id: int, ts_ms: int
    ) -> list[DetectionObservation]:
        self.seen.append((frame, frame_id, ts_ms))
        return [
            DetectionObservation(
                camera_id=camera_id,
                frame_id=frame_id,
                ts_ms=ts_ms,
                bbox=b,
                class_name="person",
                confidence=0.8,
                model_version=self.model_version,
            )
            for b in self.boxes
        ]


def test_crop_detector_cuts_the_original_frame_and_maps_boxes_back() -> None:
    inner = FakeDetector([box(0.5, 0.25, 0.6, 0.75), box(0.0, 0.3, 0.1, 0.6)])
    region = CropRegion(0.521, 0.002, 0.889, 0.713)
    detector = CropDetector(inner, region)

    found = detector.detect(FakeImage(H, W), camera_id="G421", frame_id=42, ts_ms=1400)

    crop, frame_id, ts_ms = inner.seen[0]
    assert crop.cut == (slice(2, 765), slice(1000, 1707))
    assert (frame_id, ts_ms) == (42, 1400)  # original frame identity is kept
    (only,) = found  # the second box touches the inner left crop edge
    assert detector.dropped_crop_clipped == 1
    assert only.frame_id == 42
    assert only.ts_ms == 1400
    assert only.bbox.x_min == pytest.approx((1000 + 0.5 * 707) / W)
    assert only.bbox.y_max == pytest.approx((2 + 0.75 * 763) / H)
    assert detector.model_version == inner.model_version


def test_crop_clipped_boxes_can_be_kept() -> None:
    inner = FakeDetector([box(0.0, 0.3, 0.1, 0.6)])
    detector = CropDetector(inner, CropRegion(0.5, 0.0, 0.9, 0.7), drop_crop_clipped=False)

    found = detector.detect(FakeImage(H, W), camera_id="G421", frame_id=0, ts_ms=0)

    assert len(found) == 1
    assert detector.dropped_crop_clipped == 0


def test_gate_points_are_read_from_the_camera_configuration(tmp_path: Path) -> None:
    config = tmp_path / "cam.json"
    gate = {"gate_id": "door", "threshold": [[0.1, 0.2], [0.3, 0.4]], "interior": [[0.5, 0.6]]}
    config.write_text(json.dumps({"gates": [gate]}), "utf-8")

    assert gate_points(config, "door") == [(0.1, 0.2), (0.3, 0.4), (0.5, 0.6)]
    with pytest.raises(ValueError, match="no gate"):
        gate_points(config, "missing")


def test_the_real_g421_gate_gives_the_documented_crop() -> None:
    config = Path(__file__).parents[2] / "config" / "cameras" / "visitor_events" / "G421.json"
    if not config.is_file():
        pytest.skip("G421 camera configuration not present")

    region = crop_from_gate(
        gate_points(config, "glass_right"), pad_x=0.08, head_room=0.40, pad_bottom=0.15
    )

    assert region.pixels(W, H) == (1000, 2, 1707, 765)


def record(index: int, *boxes: BoundingBox, run_id: str = "det") -> FrameObservationRecord:
    return FrameObservationRecord(
        run_id=run_id,
        camera_id="G421",
        frame_index=index,
        ts_ms=index * 100,
        ts_source="pts",
        frame_width=W,
        frame_height=H,
        detections=tuple(
            FrameDetection(class_label="person", confidence=0.8, bbox=b, model_version="m@1")
            for b in boxes
        ),
    )


def test_inner_region_only_shrinks_edges_inside_the_frame() -> None:
    inner = inner_region(CropRegion(0.5, 0.0, 0.9, 0.7), 0.03)

    assert (inner.x0, inner.y0, inner.x1, inner.y1) == pytest.approx((0.53, 0.0, 0.87, 0.67))


def test_fusion_takes_each_person_from_exactly_one_pipeline() -> None:
    inner = CropRegion(0.55, 0.0, 0.85, 0.65)
    outside = box(0.10, 0.5, 0.20, 0.9)  # global only
    door_global = box(0.60, 0.2, 0.66, 0.5)  # the global pipeline's box of the door person
    door_crop = box(0.601, 0.19, 0.662, 0.51)  # the doorway pipeline's box of that person
    crop_only_outside = box(0.86, 0.3, 0.88, 0.5)  # doorway box centred outside the inner area

    fused = fuse_records(
        record(3, outside, door_global),
        record(3, door_crop, crop_only_outside, run_id="door"),
        inner,
        run_id="fused",
    )

    assert [d.bbox for d in fused.detections] == [outside, door_crop]
    assert fused.run_id == "fused"
    assert (fused.frame_index, fused.ts_ms) == (3, 300)


def test_fusion_refuses_different_frames() -> None:
    with pytest.raises(ValueError, match="cannot fuse"):
        fuse_records(record(3), record(4), CropRegion(0.5, 0.0, 0.9, 0.7), run_id="f")


def _docstring_commands() -> list[list[str]]:
    """The usage examples in the experiments CLI docstring, as argv lists."""
    import shlex

    from delever_visitors.vision.experiments import __main__ as cli

    doc = (cli.__doc__ or "").replace("\\\n", " ")
    prefix = "python -m delever_visitors.vision.experiments"
    commands = []
    for line in doc.splitlines():
        line = line.strip()
        if line.startswith(prefix):
            # optional groups `[...]` are dropped; the required arguments stay
            argv = shlex.split(line[len(prefix) :])
            kept, depth = [], 0
            for token in argv:
                depth += token.count("[")
                if depth == 0:
                    kept.append(token)
                depth -= token.count("]")
            commands.append(kept)
    return commands


def test_cli_docstring_examples_parse() -> None:
    # Regression (Stage 4C): the docstring documented `--tracker botsort`, which the
    # parser does not accept, so the documented BoT-SORT replay command failed.
    from delever_visitors.vision.experiments.__main__ import build_parser

    commands = _docstring_commands()
    assert {c[0] for c in commands} == {"doorway-track", "tracker-replay"}
    for argv in commands:
        build_parser().parse_args(argv)
