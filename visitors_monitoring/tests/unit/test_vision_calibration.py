"""Calibration frame extraction with fake image tools (no OpenCV, no video)."""

import json
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from delever_visitors.core.errors import OutputExistsError, VideoDecodeError
from delever_visitors.core.settings import Settings
from delever_visitors.vision.calibration import (
    CalibrationManifest,
    CalibrationPaths,
    GridLine,
    TimestampMatcher,
    end_tolerance_ms,
    extract_calibration_frames,
    frame_file_stem,
    grid_labels,
    grid_lines,
    parse_requested_times,
)
from delever_visitors.vision.frames import SourceMetadata, VideoFrame
from delever_visitors.vision.worker import build_parser

WIDTH, HEIGHT = 1920, 1080


def frame(index: int, ts_ms: int) -> VideoFrame:
    return VideoFrame("g421_cal", "G421", index, ts_ms, "pts", WIDTH, HEIGHT, image=f"img{index}")


def stream_30fps(seconds: float) -> Iterator[VideoFrame]:
    """Frames of a 30 fps clip, generated lazily (like a decoder)."""
    count = int(seconds * 30)
    for index in range(count):
        yield frame(index, round(index * 1000 / 30))


METADATA = SourceMetadata(
    camera_id="G421",
    source_type="file",
    source_label="cafe_calibration.avi",
    width=WIDTH,
    height=HEIGHT,
    nominal_fps=30.0,
    reported_frame_count=9000,
    reported_duration_ms=300_000,
)


class FakeTools:
    """Records image operations; writes tiny marker files so paths can be checked."""

    def __init__(self) -> None:
        self.written: list[Path] = []
        self.grid_calls: list[tuple[Any, tuple[GridLine, ...]]] = []
        self.sheet_tiles: list[str] = []

    def write_png(self, path: Path, image: Any) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(str(image), encoding="utf-8")
        self.written.append(path)

    def with_grid(self, image: Any, lines: Sequence[GridLine]) -> Any:
        self.grid_calls.append((image, tuple(lines)))
        return f"grid:{image}"

    def thumbnail(self, image: Any, width: int) -> Any:
        return f"thumb{width}:{image}"

    def contact_sheet(self, tiles: Sequence[tuple[Any, str]], columns: int) -> Any:
        self.sheet_tiles = [label for _, label in tiles]
        return f"sheet:{len(tiles)}x{columns}"


def fixed_now() -> datetime:
    return datetime(2026, 12, 19, 12, 0, tzinfo=UTC)


def extract(
    tmp_path: Path,
    frames: Iterator[VideoFrame],
    seconds: Sequence[float],
    tools: FakeTools,
    **kwargs: Any,
) -> CalibrationManifest:
    paths = CalibrationPaths.for_run(tmp_path, "G421", "g421_cal")
    paths.prepare(overwrite=False)
    return extract_calibration_frames(
        frames,
        camera_id="G421",
        run_id="g421_cal",
        video_file="cafe_calibration.avi",
        metadata=METADATA,
        requested_ms=parse_requested_times(seconds),
        paths=paths,
        tools=tools,
        utc_now=fixed_now,
        **kwargs,
    )


# --- Requested times ------------------------------------------------------------------------


def test_requested_times_are_sorted_unique_milliseconds() -> None:
    assert parse_requested_times([60, 0, 30.5, 60.0, 0.0004]) == (0, 30_500, 60_000)


@pytest.mark.parametrize(
    ("values", "message"),
    [
        ([], "at least one"),
        ([-1.0], "negative"),
        ([float("nan")], "finite"),
        ([float("inf")], "finite"),
        ([90_000.0], "24 hours"),
        ([1.0] * 101, "at most"),
    ],
)
def test_invalid_requested_times(values: list[float], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        parse_requested_times(values)


# --- Nearest-frame matching ------------------------------------------------------------------


def test_nearest_frame_wins_and_ties_go_to_the_earlier_frame() -> None:
    matcher = TimestampMatcher([45, 50, 75])
    decided: list[tuple[int, int]] = []
    for index, ts in enumerate([0, 40, 60, 80]):
        decided += [(t, f.frame_index) for t, f in matcher.offer(frame(index, ts))]

    # 45 -> 40 (5 ms away); 50 -> tie between 40 and 60 -> earlier (40); 75 -> 80.
    assert decided == [(45, 1), (50, 1), (75, 3)]
    assert matcher.done


def test_exact_and_first_frame_matches() -> None:
    matcher = TimestampMatcher([0, 40])

    first = matcher.offer(frame(0, 0))
    second = matcher.offer(frame(1, 40))

    assert [(t, f.frame_index) for t, f in first] == [(0, 0)]
    assert [(t, f.frame_index) for t, f in second] == [(40, 1)]


def test_requests_after_the_end_are_out_of_range() -> None:
    matcher = TimestampMatcher([980, 1033, 5000])
    for index in range(30):  # 30 fps, last frame at 967 ms
        matcher.offer(frame(index, round(index * 1000 / 30)))

    resolved = matcher.finish(end_tolerance_ms(30.0))

    assert [(t, None if f is None else f.frame_index) for t, f in resolved] == [
        (980, 29),  # within one frame interval of the last frame
        (1033, None),
        (5000, None),
    ]


@pytest.mark.parametrize(("fps", "expected"), [(30.0, 34), (25.0, 40), (None, 0), (0.0, 0)])
def test_end_tolerance(fps: float | None, expected: int) -> None:
    assert end_tolerance_ms(fps) == expected


# --- Coordinate grid -------------------------------------------------------------------------


def test_grid_lines_cover_both_borders_in_normalised_and_pixel_units() -> None:
    lines = grid_lines(WIDTH, HEIGHT, 10)
    vertical = [line for line in lines if line.axis == "x"]
    horizontal = [line for line in lines if line.axis == "y"]

    assert len(vertical) == len(horizontal) == 11
    assert (vertical[0].normalized, vertical[0].pixel) == (0.0, 0)
    assert (vertical[-1].normalized, vertical[-1].pixel) == (1.0, WIDTH - 1)
    assert vertical[5].pixel == round(0.5 * (WIDTH - 1))
    assert (horizontal[-1].normalized, horizontal[-1].pixel) == (1.0, HEIGHT - 1)


def approximate_text_size(text: str) -> tuple[int, int]:
    """Roughly OpenCV's Hershey simplex font at scale 0.6 (11 px per character)."""
    return 11 * len(text), 13


def overlaps(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


@pytest.mark.parametrize(("width", "height"), [(1920, 1072), (1920, 1080), (1280, 720)])
@pytest.mark.parametrize("divisions", [5, 10])
def test_grid_labels_do_not_overlap_and_stay_inside(
    width: int, height: int, divisions: int
) -> None:
    # Regression: the x=0.90 / x=1.00 labels and the corner labels used to collide.
    labels = grid_labels(grid_lines(width, height, divisions), width, height, approximate_text_size)
    boxes = [label.box for label in labels]

    assert len(labels) == 3 * (divisions + 1)  # two rows per x line, one per y line
    for index, box in enumerate(boxes):
        assert box[0] >= -2
        assert box[2] <= width + 2
        assert box[1] >= -2
        assert box[3] <= height + 4
        for other in boxes[index + 1 :]:
            assert not overlaps(box, other), (box, other)


def test_grid_labels_name_both_units() -> None:
    labels = grid_labels(grid_lines(1920, 1072, 10), 1920, 1072, approximate_text_size)
    texts = [label.text for label in labels]

    assert "x=0.50" in texts
    assert "960px" in texts
    assert "y=0.50 (536px)" in texts
    last_x = next(label for label in labels if label.text == "x=1.00")
    assert last_x.left + last_x.width <= 1919  # right-aligned against the last line


@pytest.mark.parametrize("divisions", [0, 1, 41])
def test_grid_division_limits(divisions: int) -> None:
    with pytest.raises(ValueError, match="grid divisions"):
        grid_lines(WIDTH, HEIGHT, divisions)


# --- Output paths ---------------------------------------------------------------------------


def test_output_layout_and_names(tmp_path: Path) -> None:
    paths = CalibrationPaths.for_run(tmp_path, "G421", "g421_cal")

    assert paths.root == tmp_path / "G421" / "g421_cal"
    assert paths.frames_dir == paths.root / "frames"
    assert paths.grid_dir == paths.root / "grid"
    assert paths.manifest == paths.root / "manifest.json"
    stem = frame_file_stem("G421", "g421_cal", 30_000, 900)
    assert stem == "G421_g421_cal_req000030000ms_f0000900"


@pytest.mark.parametrize(("camera", "run"), [("G 421", "ok"), ("G421", "../escape"), ("CON", "x")])
def test_unsafe_identifiers_are_rejected(tmp_path: Path, camera: str, run: str) -> None:
    with pytest.raises(ValueError, match="cannot be used in output paths"):
        CalibrationPaths.for_run(tmp_path, camera, run)


def test_runs_are_isolated_and_not_overwritten(tmp_path: Path) -> None:
    extract(tmp_path, stream_30fps(2), [0, 1], FakeTools())
    other = CalibrationPaths.for_run(tmp_path, "G421", "g421_main")
    other.prepare(overwrite=False)  # a different run never collides

    with pytest.raises(OutputExistsError, match="--overwrite"):
        CalibrationPaths.for_run(tmp_path, "G421", "g421_cal").prepare(overwrite=False)

    again = CalibrationPaths.for_run(tmp_path, "G421", "g421_cal")
    again.prepare(overwrite=True)
    assert not again.manifest.exists()
    assert list(again.frames_dir.glob("*.png")) == []


# --- Extraction -----------------------------------------------------------------------------


def test_manifest_records_requested_and_actual_times(tmp_path: Path) -> None:
    tools = FakeTools()

    manifest = extract(tmp_path, stream_30fps(10), [0, 2.5, 5], tools)

    extracted = [entry for entry in manifest.frames if entry.status == "extracted"]
    assert [entry.requested_ms for entry in extracted] == [0, 2500, 5000]
    assert [entry.frame_index for entry in extracted] == [0, 75, 150]
    assert [entry.actual_ts_ms for entry in extracted] == [0, 2500, 5000]
    assert all(entry.offset_ms == 0 for entry in extracted)
    assert all((entry.width, entry.height) == (WIDTH, HEIGHT) for entry in extracted)
    assert extracted[1].clean_file == "frames/G421_g421_cal_req000002500ms_f0000075.png"
    assert extracted[1].grid_file is None
    assert manifest.source.reported_frame_count == 9000


def test_decoding_stops_after_the_last_requested_time(tmp_path: Path) -> None:
    manifest = extract(tmp_path, stream_30fps(300), [1, 2], FakeTools())

    assert manifest.stopped_after_last_request
    assert manifest.frames_decoded == 61  # frames 0..60 (60 is the first at/after 2 s)
    assert manifest.last_decoded_ts_ms == 2000


def test_clean_and_grid_images_are_separate(tmp_path: Path) -> None:
    tools = FakeTools()

    manifest = extract(tmp_path, stream_30fps(2), [1], tools, grid_divisions=10)

    entry = manifest.frames[0]
    assert entry.clean_file is not None
    assert entry.grid_file is not None
    assert entry.clean_file.startswith("frames/")
    assert entry.grid_file.startswith("grid/")
    root = tmp_path / "G421" / "g421_cal"
    assert (root / entry.clean_file).read_text(encoding="utf-8") == "img30"  # untouched image
    assert (root / entry.grid_file).read_text(encoding="utf-8") == "grid:img30"
    image, lines = tools.grid_calls[0]
    assert image == "img30"
    assert len(lines) == 22
    assert manifest.grid_divisions == 10


def test_contact_sheet_is_labelled(tmp_path: Path) -> None:
    tools = FakeTools()

    manifest = extract(tmp_path, stream_30fps(5), [0, 4], tools, contact_sheet=True)

    assert manifest.contact_sheet == "contact_sheet.png"
    assert len(tools.sheet_tiles) == 2
    assert "G421" in tools.sheet_tiles[1]
    assert "req 4.00s" in tools.sheet_tiles[1]
    assert "frame 120" in tools.sheet_tiles[1]


def test_out_of_range_requests_are_listed_without_images(tmp_path: Path) -> None:
    tools = FakeTools()

    manifest = extract(tmp_path, stream_30fps(3), [1, 60, 600], tools)

    statuses = {entry.requested_ms: entry.status for entry in manifest.frames}
    assert statuses == {1000: "extracted", 60_000: "out_of_range", 600_000: "out_of_range"}
    assert [entry.requested_s for entry in manifest.out_of_range] == [60.0, 600.0]
    assert not manifest.stopped_after_last_request
    assert len(tools.written) == 1


def test_manifest_file_is_complete_json(tmp_path: Path) -> None:
    extract(tmp_path, stream_30fps(2), [0.5], FakeTools())

    saved = json.loads((tmp_path / "G421" / "g421_cal" / "manifest.json").read_text("utf-8"))

    assert saved["camera_id"] == "G421"
    assert saved["run_id"] == "g421_cal"
    assert saved["video_file"] == "cafe_calibration.avi"
    assert saved["frames"][0]["requested_s"] == 0.5
    assert saved["frames"][0]["actual_ts_ms"] == 500
    assert "top-left" in saved["coordinate_convention"]
    assert not (tmp_path / "G421" / "g421_cal" / "manifest.json.tmp").exists()


def test_empty_stream_is_a_decode_error(tmp_path: Path) -> None:
    with pytest.raises(VideoDecodeError):
        extract(tmp_path, iter([]), [0], FakeTools())


# --- Command line ---------------------------------------------------------------------------


def test_frames_command_arguments(tmp_path: Path) -> None:
    parser = build_parser(Settings(project_root=tmp_path))

    args = parser.parse_args(
        [
            "frames",
            "--video",
            "data/raw/visitors/cafe_calibration.avi",
            "--camera-id",
            "G421",
            "--run-id",
            "g421_cal",
            "--at",
            "0",
            "30",
            "60.5",
            "--grid",
            "--contact-sheet",
        ]
    )

    assert args.command == "frames"
    assert args.at == [0.0, 30.0, 60.5]
    assert args.grid is True
    assert args.contact_sheet is True
    assert args.grid_divisions == 10
    assert args.output_dir == tmp_path / "outputs" / "calibration"
    assert args.timestamps == "auto"


def test_existing_commands_keep_their_flags(tmp_path: Path) -> None:
    parser = build_parser(Settings(project_root=tmp_path))

    detect = parser.parse_args(
        [
            "detect",
            "--video",
            "clip.avi",
            "--camera-id",
            "G421",
            "--run-id",
            "r1",
            "--weights",
            "models/visitors/yolo11n.pt",
            "--device",
            "cuda:0",
            "--conf",
            "0.35",
            "--iou",
            "0.5",
            "--imgsz",
            "960",
            "--target-fps",
            "5",
            "--start-ms",
            "200000",
            "--end-ms",
            "295000",
            "--half",
            "--annotate",
        ]
    )

    assert (detect.start_ms, detect.end_ms) == (200_000, 295_000)
    assert (detect.conf, detect.iou, detect.imgsz, detect.target_fps) == (0.35, 0.5, 960, 5.0)
    assert detect.half is True
    assert detect.annotate is True
