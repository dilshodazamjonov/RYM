"""Calibration frame extraction: still images for drawing camera geometry by hand.

    python -m delever_visitors.vision frames --video PATH --camera-id G421 \
        --run-id g421_cal --at 0 30 60 [--grid] [--contact-sheet]

The recording is decoded sequentially through the normal recorded source (so
frame indices and `ts_ms` are exactly those every other stage uses) and
decoding stops right after the last requested time. Each requested time gets
the decoded frame *nearest* to it (ties go to the earlier frame). Only the
previous frame and small contact-sheet thumbnails are kept in memory; every
selected frame is written to disk immediately.

Output (`outputs/calibration/<camera_id>/<run_id>/`):

    frames/<camera>_<run>_req<ms>ms_f<index>.png       original resolution, untouched
    grid/<camera>_<run>_req<ms>ms_f<index>_grid.png    copy with a coordinate grid (--grid)
    contact_sheet.png                                   labelled thumbnails (--contact-sheet)
    manifest.json                                       written last; its presence means complete

The grid labels lines with normalised coordinates (fractions of width and
height, origin top-left), the convention of the camera configuration files,
plus the pixel position. No geometry is drawn or assumed: entrance lines and
zones are defined later from these images.

A requested time beyond the last decoded frame (by more than one nominal
frame interval) is listed as `out_of_range` in the manifest with no image.
"""

import math
import os
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from fractions import Fraction
from pathlib import Path
from typing import Any, Final, Literal, Protocol, Self

from pydantic import BaseModel, ConfigDict

from delever_visitors.core.errors import OutputExistsError, VideoDecodeError
from delever_visitors.vision.export.observations import safe_path_component
from delever_visitors.vision.frames import SourceMetadata, VideoFrame
from delever_visitors.vision.optional_deps import import_cv2, import_numpy

MAX_REQUESTED_TIMES: Final = 100
MAX_REQUESTED_SECONDS: Final = 24 * 3600
DEFAULT_GRID_DIVISIONS: Final = 10
MIN_GRID_DIVISIONS: Final = 2
MAX_GRID_DIVISIONS: Final = 40
THUMBNAIL_WIDTH: Final = 480
CONTACT_SHEET_COLUMNS: Final = 3

_GRID_COLOR: Final = (0, 255, 255)
_LABEL_COLOR: Final = (255, 255, 255)
_LABEL_BACKGROUND: Final = (0, 0, 0)


# --- Requested times ---------------------------------------------------------------------


def parse_requested_times(seconds: Sequence[float]) -> tuple[int, ...]:
    """Validate requested times (seconds) and return sorted unique milliseconds."""
    if not seconds:
        raise ValueError("request at least one time with --at")
    if len(seconds) > MAX_REQUESTED_TIMES:
        raise ValueError(f"request at most {MAX_REQUESTED_TIMES} times per extraction")
    result: set[int] = set()
    for value in seconds:
        if not math.isfinite(value):
            raise ValueError(f"invalid time {value!r}: use a finite number of seconds")
        if value < 0:
            raise ValueError(f"invalid time {value!r}: times must not be negative")
        if value > MAX_REQUESTED_SECONDS:
            raise ValueError(f"invalid time {value!r}: more than 24 hours")
        result.add(round(value * 1000))
    return tuple(sorted(result))


class TimestampMatcher:
    """Streams decoded frames and assigns each requested time its nearest frame.

    Feed frames in decode order with `offer`; it returns the (requested_ms,
    frame) pairs that can be decided as soon as a frame at or after the
    requested time arrives. After the stream ends, `finish` resolves the rest:
    within `tolerance_ms` after the last frame they get the last frame,
    otherwise None (out of range).
    """

    def __init__(self, requested_ms: Sequence[int]) -> None:
        self._targets = sorted(set(requested_ms))
        self._next = 0
        self._previous: VideoFrame | None = None

    @property
    def done(self) -> bool:
        return self._next >= len(self._targets)

    def offer(self, frame: VideoFrame) -> list[tuple[int, VideoFrame]]:
        decided: list[tuple[int, VideoFrame]] = []
        while not self.done and frame.ts_ms >= self._targets[self._next]:
            target = self._targets[self._next]
            previous = self._previous
            if previous is not None and target - previous.ts_ms <= frame.ts_ms - target:
                decided.append((target, previous))
            else:
                decided.append((target, frame))
            self._next += 1
        self._previous = frame
        return decided

    def finish(self, tolerance_ms: int) -> list[tuple[int, VideoFrame | None]]:
        remaining = self._targets[self._next :]
        self._next = len(self._targets)
        last = self._previous
        return [
            (target, last if last is not None and target - last.ts_ms <= tolerance_ms else None)
            for target in remaining
        ]


def end_tolerance_ms(nominal_fps: float | None) -> int:
    """One nominal frame interval (0 when the frame rate is unknown)."""
    if nominal_fps is None or not math.isfinite(nominal_fps) or nominal_fps <= 0:
        return 0
    return math.ceil(1000 / Fraction(nominal_fps).limit_denominator(1001))


# --- Coordinate grid -----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class GridLine:
    """A vertical (`x`) or horizontal (`y`) line at a normalised position."""

    axis: Literal["x", "y"]
    normalized: float
    pixel: int


def grid_lines(width: int, height: int, divisions: int) -> tuple[GridLine, ...]:
    """Lines at i / divisions of the frame, including both borders."""
    if width < 1 or height < 1:
        raise ValueError("frame size must be positive")
    if not MIN_GRID_DIVISIONS <= divisions <= MAX_GRID_DIVISIONS:
        raise ValueError(
            f"grid divisions must be between {MIN_GRID_DIVISIONS} and {MAX_GRID_DIVISIONS}"
        )
    fractions = [step / divisions for step in range(divisions + 1)]
    vertical = [GridLine("x", value, round(value * (width - 1))) for value in fractions]
    horizontal = [GridLine("y", value, round(value * (height - 1))) for value in fractions]
    return (*vertical, *horizontal)


@dataclass(frozen=True, slots=True)
class GridLabel:
    """A label's text and its box in pixels (`baseline` is the text's bottom)."""

    text: str
    left: int
    baseline: int
    width: int
    height: int

    @property
    def box(self) -> tuple[int, int, int, int]:
        """(left, top, right, bottom), including a small margin."""
        return (
            self.left - 2,
            self.baseline - self.height - 2,
            self.left + self.width + 2,
            self.baseline + 4,
        )


TextMeasure = Callable[[str], tuple[int, int]]

_LABEL_GAP: Final = 4


def grid_labels(
    lines: Sequence[GridLine], width: int, height: int, measure: TextMeasure
) -> list[GridLabel]:
    """Non-overlapping label positions for grid lines (up to 20 divisions on HD frames).

    Vertical lines get a two-row label ("x=0.30" / "576px") along the top
    edge, right of the line (left of it when it would leave the frame).
    Neighbouring vertical lines alternate between two row pairs, so labels of
    adjacent lines never share a row. Horizontal lines get "y=0.30 (321px)"
    at the left edge, above the line, pushed down below the top labels and
    below the previous horizontal label when they would collide.
    """
    labels: list[GridLabel] = []
    top_rows_bottom = 0
    row_step = 0
    for index, line in enumerate(line for line in lines if line.axis == "x"):
        texts = (f"x={line.normalized:.2f}", f"{line.pixel}px")
        sizes = [measure(text) for text in texts]
        text_width = max(size[0] for size in sizes)
        text_height = max(size[1] for size in sizes)
        row_step = text_height + 2 * _LABEL_GAP
        left = line.pixel + _LABEL_GAP
        if left + text_width > width - 1:
            left = max(0, line.pixel - _LABEL_GAP - text_width)
        first = _LABEL_GAP + text_height + (index % 2) * 2 * row_step
        second = first + row_step
        labels.append(GridLabel(texts[0], left, first, sizes[0][0], sizes[0][1]))
        labels.append(GridLabel(texts[1], left, second, sizes[1][0], sizes[1][1]))
        top_rows_bottom = max(top_rows_bottom, second + 2 * _LABEL_GAP)
    previous_baseline: int | None = None
    for line in (line for line in lines if line.axis == "y"):
        text = f"y={line.normalized:.2f} ({line.pixel}px)"
        text_width, text_height = measure(text)
        baseline = line.pixel - _LABEL_GAP
        if baseline - text_height < top_rows_bottom:
            baseline = max(line.pixel, top_rows_bottom) + text_height + _LABEL_GAP
        if previous_baseline is not None:
            baseline = max(baseline, previous_baseline + text_height + 2 * _LABEL_GAP)
        baseline = min(baseline, height - _LABEL_GAP)
        previous_baseline = baseline
        labels.append(GridLabel(text, _LABEL_GAP, baseline, text_width, text_height))
    return labels


# --- Output locations ----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class CalibrationPaths:
    root: Path
    frames_dir: Path
    grid_dir: Path
    contact_sheet: Path
    manifest: Path

    @classmethod
    def for_run(cls, output_dir: Path, camera_id: str, run_id: str) -> Self:
        root = (
            output_dir
            / safe_path_component("camera_id", camera_id)
            / safe_path_component("run_id", run_id)
        )
        return cls(
            root=root,
            frames_dir=root / "frames",
            grid_dir=root / "grid",
            contact_sheet=root / "contact_sheet.png",
            manifest=root / "manifest.json",
        )

    def prepare(self, *, overwrite: bool) -> None:
        """Refuse to mix runs: an existing extraction is replaced only with `overwrite`."""
        existing = [
            path
            for path in (self.manifest, self.contact_sheet, self.frames_dir, self.grid_dir)
            if path.exists()
        ]
        if existing and not overwrite:
            raise OutputExistsError(
                f"Calibration output already exists in {self.root}. "
                "Use a new --run-id or --overwrite."
            )
        for directory in (self.frames_dir, self.grid_dir):
            if directory.exists():
                for child in directory.glob("*.png"):
                    child.unlink()
        for path in (self.manifest, self.contact_sheet):
            path.unlink(missing_ok=True)
        self.frames_dir.mkdir(parents=True, exist_ok=True)


def frame_file_stem(camera_id: str, run_id: str, requested_ms: int, frame_index: int) -> str:
    return f"{camera_id}_{run_id}_req{requested_ms:09d}ms_f{frame_index:07d}"


# --- Manifest ------------------------------------------------------------------------------


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ExtractedFrame(_Model):
    requested_s: float
    requested_ms: int
    status: Literal["extracted", "out_of_range"]
    frame_index: int | None = None
    actual_ts_ms: int | None = None
    # actual_ts_ms - requested_ms (negative: the chosen frame is slightly earlier).
    offset_ms: int | None = None
    ts_source: str | None = None
    width: int | None = None
    height: int | None = None
    # Paths relative to the calibration run directory.
    clean_file: str | None = None
    grid_file: str | None = None


class CalibrationManifest(_Model):
    schema_version: Literal["1.0"] = "1.0"
    camera_id: str
    run_id: str
    video_file: str
    created_at_utc: datetime
    source: SourceMetadata
    timestamp_mode: str
    coordinate_convention: str = (
        "grid labels: normalised x (left to right) and y (top to bottom) in [0, 1], "
        "origin at the top-left corner of the full frame; pixel = normalised * (size - 1)"
    )
    grid_divisions: int | None
    contact_sheet: str | None
    frames_decoded: int
    last_decoded_ts_ms: int | None
    stopped_after_last_request: bool
    frames: tuple[ExtractedFrame, ...]
    warnings: tuple[str, ...] = ()

    @property
    def out_of_range(self) -> list[ExtractedFrame]:
        return [frame for frame in self.frames if frame.status == "out_of_range"]


# --- Image operations ----------------------------------------------------------------------


class ImageTools(Protocol):
    """Image operations used by the extractor (OpenCV in production, fakes in tests)."""

    def write_png(self, path: Path, image: Any) -> None: ...

    def with_grid(self, image: Any, lines: Sequence[GridLine]) -> Any: ...

    def thumbnail(self, image: Any, width: int) -> Any: ...

    def contact_sheet(self, tiles: Sequence[tuple[Any, str]], columns: int) -> Any: ...


class OpenCVImageTools:
    """`ImageTools` with OpenCV and NumPy (imported on first use)."""

    def __init__(self, cv2_module: Any = None, numpy_module: Any = None) -> None:
        self._cv2 = cv2_module
        self._np = numpy_module

    def _modules(self) -> tuple[Any, Any]:
        if self._cv2 is None:
            self._cv2 = import_cv2()
        if self._np is None:
            self._np = import_numpy()
        return self._cv2, self._np

    def write_png(self, path: Path, image: Any) -> None:
        cv2, _ = self._modules()
        path.parent.mkdir(parents=True, exist_ok=True)
        if not bool(cv2.imwrite(str(path), image)):
            raise OSError(f"Could not write {path}")

    def with_grid(self, image: Any, lines: Sequence[GridLine]) -> Any:
        cv2, _ = self._modules()
        canvas = image.copy()
        height, width = canvas.shape[:2]
        scale = max(0.4, min(width, height) / 1800)
        thickness = max(1, round(min(width, height) / 1000))
        font = cv2.FONT_HERSHEY_SIMPLEX

        def measure(text: str) -> tuple[int, int]:
            (text_width, text_height), _ = cv2.getTextSize(text, font, scale, thickness)
            return int(text_width), int(text_height)

        for line in lines:
            if line.axis == "x":
                cv2.line(canvas, (line.pixel, 0), (line.pixel, height - 1), _GRID_COLOR, thickness)
            else:
                cv2.line(canvas, (0, line.pixel), (width - 1, line.pixel), _GRID_COLOR, thickness)
        for label in grid_labels(lines, width, height, measure):
            left, top, right, bottom = label.box
            cv2.rectangle(canvas, (left, top), (right, bottom), _LABEL_BACKGROUND, -1)
            origin = (label.left, label.baseline)
            cv2.putText(canvas, label.text, origin, font, scale, _GRID_COLOR, thickness)
        return canvas

    def thumbnail(self, image: Any, width: int) -> Any:
        cv2, _ = self._modules()
        height, original_width = image.shape[:2]
        new_height = max(1, round(height * width / original_width))
        return cv2.resize(image, (width, new_height), interpolation=cv2.INTER_AREA)

    def contact_sheet(self, tiles: Sequence[tuple[Any, str]], columns: int) -> Any:
        cv2, np = self._modules()
        label_height = 28
        tile_width = max(tile.shape[1] for tile, _ in tiles)
        tile_height = max(tile.shape[0] for tile, _ in tiles) + label_height
        rows = math.ceil(len(tiles) / columns)
        sheet = np.zeros((rows * tile_height, columns * tile_width, 3), dtype=np.uint8)
        for position, (tile, label) in enumerate(tiles):
            row, column = divmod(position, columns)
            top = row * tile_height + label_height
            left = column * tile_width
            sheet[top : top + tile.shape[0], left : left + tile.shape[1]] = tile
            origin = (left + 6, top - 9)
            cv2.putText(sheet, label, origin, cv2.FONT_HERSHEY_SIMPLEX, 0.5, _LABEL_COLOR, 1)
        return sheet


# --- Extraction ----------------------------------------------------------------------------


def _label(camera_id: str, requested_ms: int, frame: VideoFrame) -> str:
    return (
        f"{camera_id}  req {requested_ms / 1000:.2f}s  t={frame.ts_ms / 1000:.3f}s  "
        f"frame {frame.frame_index}"
    )


def extract_calibration_frames(
    frames: Iterable[VideoFrame],
    *,
    camera_id: str,
    run_id: str,
    video_file: str,
    metadata: SourceMetadata,
    requested_ms: Sequence[int],
    paths: CalibrationPaths,
    tools: ImageTools,
    timestamp_mode: str = "auto",
    grid_divisions: int | None = None,
    contact_sheet: bool = False,
    warnings: Callable[[], Sequence[str]] = lambda: (),
    utc_now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> CalibrationManifest:
    """Save the frames nearest to `requested_ms` and write the manifest.

    `frames` must be in decode order (a recorded source's `frames()`);
    iteration stops after the last requested time. `paths.prepare()` must
    have been called.
    """
    if grid_divisions is not None:
        grid_lines(1, 1, grid_divisions)  # validate before decoding anything
    matcher = TimestampMatcher(requested_ms)
    saved: dict[int, ExtractedFrame] = {}
    thumbnails: list[tuple[Any, str]] = []
    frames_decoded = 0
    last_ts: int | None = None

    def save(target: int, frame: VideoFrame) -> None:
        stem = frame_file_stem(camera_id, run_id, target, frame.frame_index)
        clean = paths.frames_dir / f"{stem}.png"
        tools.write_png(clean, frame.image)
        grid_file: str | None = None
        if grid_divisions is not None:
            lines = grid_lines(frame.width, frame.height, grid_divisions)
            grid_path = paths.grid_dir / f"{stem}_grid.png"
            tools.write_png(grid_path, tools.with_grid(frame.image, lines))
            grid_file = grid_path.relative_to(paths.root).as_posix()
        if contact_sheet:
            thumbnails.append(
                (tools.thumbnail(frame.image, THUMBNAIL_WIDTH), _label(camera_id, target, frame))
            )
        saved[target] = ExtractedFrame(
            requested_s=target / 1000,
            requested_ms=target,
            status="extracted",
            frame_index=frame.frame_index,
            actual_ts_ms=frame.ts_ms,
            offset_ms=frame.ts_ms - target,
            ts_source=frame.ts_source,
            width=frame.width,
            height=frame.height,
            clean_file=clean.relative_to(paths.root).as_posix(),
            grid_file=grid_file,
        )

    for frame in frames:
        frames_decoded += 1
        last_ts = frame.ts_ms
        for target, chosen in matcher.offer(frame):
            save(target, chosen)
        if matcher.done:
            break
    stopped_early = matcher.done and frames_decoded > 0
    if frames_decoded == 0:
        raise VideoDecodeError(f"{video_file}: no frame could be decoded")

    for target, maybe_frame in matcher.finish(end_tolerance_ms(metadata.nominal_fps)):
        if maybe_frame is None:
            saved[target] = ExtractedFrame(
                requested_s=target / 1000, requested_ms=target, status="out_of_range"
            )
        else:
            save(target, maybe_frame)

    sheet_file: str | None = None
    if contact_sheet and thumbnails:
        tools.write_png(paths.contact_sheet, tools.contact_sheet(thumbnails, CONTACT_SHEET_COLUMNS))
        sheet_file = paths.contact_sheet.relative_to(paths.root).as_posix()

    manifest = CalibrationManifest(
        camera_id=camera_id,
        run_id=run_id,
        video_file=video_file,
        created_at_utc=utc_now(),
        source=metadata,
        timestamp_mode=timestamp_mode,
        grid_divisions=grid_divisions,
        contact_sheet=sheet_file,
        frames_decoded=frames_decoded,
        last_decoded_ts_ms=last_ts,
        stopped_after_last_request=stopped_early,
        frames=tuple(saved[target] for target in sorted(saved)),
        warnings=tuple(warnings()),
    )
    write_manifest(manifest, paths.manifest)
    return manifest


def write_manifest(manifest: CalibrationManifest, path: Path) -> None:
    """Atomic write: the manifest appears only when every image is on disk."""
    temporary = path.with_name(f"{path.name}.tmp")
    temporary.write_text(manifest.model_dump_json(indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, path)
