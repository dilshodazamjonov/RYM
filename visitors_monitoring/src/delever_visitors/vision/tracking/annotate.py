"""Optional annotated tracking video (disabled by default, never opens a window).

Each processed frame is drawn on a copy of the decoded image:

* observed confirmed tracks: a box in a stable colour of the track ID, a label
  with the anonymous ID and the detection confidence, the bottom-centre
  anchor as a dot, and a trail of recent bottom-centre positions;
* tentative tracks: a thin grey box without a label;
* a header with the camera, recording time, frame index and the number of
  confirmed tracks observed in this frame.

Predicted positions of lost tracks are not drawn, and nothing about visitors,
entries, queues or zones is shown (none of that exists yet).

Timing: frames are placed on a constant-rate output timeline exactly as in
the detection debug video (`export.annotated.TimelineScheduler`, "hold the
latest processed frame"), so the video lasts as long as the processed span of
the recording even when tracking runs at 10 FPS on a 30 FPS source.

Memory: one pending frame, and trail points only for tracks seen within the
last `trail_ms` of video time (at most `MAX_TRAIL_POINTS` each).
"""

import colorsys
import itertools
import os
import zlib
from collections import deque
from fractions import Fraction
from pathlib import Path
from typing import Any, Final

from delever_visitors.core.errors import VideoOpenError
from delever_visitors.domain.tracks import TrackedFrameRecord
from delever_visitors.vision.export.annotated import TimelineScheduler, format_video_time
from delever_visitors.vision.frames import VideoFrame
from delever_visitors.vision.optional_deps import import_cv2

MAX_TRAIL_POINTS: Final = 240
_HEADER_BACKGROUND: Final = (32, 32, 32)
_HEADER_TEXT: Final = (240, 240, 240)
_TENTATIVE_COLOR: Final = (170, 170, 170)
_OUTLINE: Final = (255, 255, 255)

Color = tuple[int, int, int]
Point = tuple[int, int]


def track_color(track_id: str) -> Color:
    """Stable BGR colour of a track ID (the same ID gets the same colour in every run)."""
    hue = (zlib.crc32(track_id.encode("utf-8")) % 360) / 360.0
    red, green, blue = colorsys.hsv_to_rgb(hue, 0.55, 0.95)
    return (round(blue * 255), round(green * 255), round(red * 255))


def track_label(track_id: str, camera_id: str) -> str:
    """Short on-screen label: `#17` for track `G421-17` of camera `G421`."""
    return "#" + track_id.removeprefix(f"{camera_id}-")


def _text_color(background: Color) -> Color:
    blue, green, red = background
    luminance = 0.114 * blue + 0.587 * green + 0.299 * red
    return (0, 0, 0) if luminance > 150 else (255, 255, 255)


class TrackTrails:
    """Recent bottom-centre pixel positions per track, bounded in time and count."""

    def __init__(self, trail_ms: int) -> None:
        self._trail_ms = trail_ms
        self._points: dict[str, deque[tuple[int, int, int]]] = {}

    def update(self, ts_ms: int, positions: dict[str, Point]) -> None:
        for track_id, (x, y) in positions.items():
            points = self._points.get(track_id)
            if points is None:
                points = deque(maxlen=MAX_TRAIL_POINTS)
                self._points[track_id] = points
            points.append((ts_ms, x, y))
        oldest = ts_ms - self._trail_ms
        for track_id in list(self._points):
            points = self._points[track_id]
            while points and points[0][0] < oldest:
                points.popleft()
            if not points:
                del self._points[track_id]

    def points(self, track_id: str) -> list[Point]:
        return [(x, y) for _, x, y in self._points.get(track_id, ())]

    def __len__(self) -> int:
        return len(self._points)


class TrackingVideoWriter:
    """Draws tracks on copies of processed frames and writes an MP4 (see module docstring)."""

    def __init__(
        self,
        path: Path,
        partial_path: Path,
        *,
        output_fps: Fraction,
        trail_ms: int,
        cv2_module: Any = None,
    ) -> None:
        self._path = path
        self._partial_path = partial_path
        self._fps = output_fps
        self._cv2: Any = cv2_module
        self._writer: Any = None
        self._size: tuple[int, int] | None = None
        self._scheduler = TimelineScheduler(output_fps)
        self._trails = TrackTrails(trail_ms)
        self._pending: Any = None
        self.frames_written = 0
        self.frames_size_mismatch = 0

    @property
    def trails(self) -> TrackTrails:
        return self._trails

    def add(self, frame: VideoFrame, record: TrackedFrameRecord) -> None:
        if (frame.frame_index, frame.ts_ms) != (record.frame_index, record.ts_ms):
            raise ValueError("the decoded frame and the tracking record are not the same frame")
        if self._writer is None:
            self._open(frame.width, frame.height)
        if (frame.width, frame.height) != self._size:
            # A video file has one frame size; frames of another size are skipped.
            self.frames_size_mismatch += 1
            return
        image = self._draw(frame, record)
        self._emit(self._pending, self._scheduler.advance(frame.ts_ms))
        self._pending = image

    def close(self, *, completed: bool, end_ts_ms: int | None = None) -> Path | None:
        """Flush the last frame; publish the file only for a completed run."""
        if self._writer is None:
            return None
        if self._pending is not None:
            self._emit(self._pending, self._scheduler.finish(end_ts_ms))
            self._pending = None
        writer, self._writer = self._writer, None
        writer.release()
        if not completed:
            return None
        os.replace(self._partial_path, self._path)
        return self._path

    def _module(self) -> Any:
        if self._cv2 is None:
            self._cv2 = import_cv2()
        return self._cv2

    def _open(self, width: int, height: int) -> None:
        cv2 = self._module()
        self._partial_path.parent.mkdir(parents=True, exist_ok=True)
        fourcc = cv2.VideoWriter_fourcc(*"mp4v")
        writer = cv2.VideoWriter(str(self._partial_path), fourcc, float(self._fps), (width, height))
        if not writer.isOpened():
            writer.release()
            raise VideoOpenError(
                "Could not open an MP4 (mp4v) video writer; this OpenCV build lacks the codec"
            )
        self._writer = writer
        self._size = (width, height)

    def _emit(self, image: Any, count: int) -> None:
        if image is None:
            return
        for _ in range(count):
            self._writer.write(image)
            self.frames_written += 1

    def _draw(self, frame: VideoFrame, record: TrackedFrameRecord) -> Any:
        cv2 = self._module()
        image = frame.image.copy()
        width, height = frame.width, frame.height
        base = min(width, height)
        scale = max(0.45, base / 1400)
        text_thickness = max(1, round(base / 700))
        box_thickness = max(2, round(base / 400))
        pad = max(2, round(5 * scale))
        font = cv2.FONT_HERSHEY_SIMPLEX
        smooth = cv2.LINE_AA

        def pixel(x: float, y: float) -> Point:
            return (round(x * (width - 1)), round(y * (height - 1)))

        header = (
            f"{record.camera_id}   {format_video_time(record.ts_ms)}   "
            f"frame {record.frame_index}   confirmed tracks visible: {record.visible_confirmed}"
        )
        (_, header_text_height), header_baseline = cv2.getTextSize(
            header, font, scale, text_thickness
        )
        header_height = header_text_height + header_baseline + 2 * pad

        observed = record.observed_tracks
        confirmed = [track for track in observed if track.status == "confirmed"]
        positions: dict[str, Point] = {}
        for track in confirmed:
            positions[track.track_id] = pixel(track.bottom_center.x, track.bottom_center.y)
        self._trails.update(record.ts_ms, positions)
        for track in confirmed:
            color = track_color(track.track_id)
            for start, end in itertools.pairwise(self._trails.points(track.track_id)):
                cv2.line(image, start, end, color, max(1, box_thickness - 1), smooth)

        for track in observed:
            box = track.bbox
            top_left = pixel(box.x_min, box.y_min)
            bottom_right = pixel(box.x_max, box.y_max)
            if track.status != "confirmed":
                cv2.rectangle(image, top_left, bottom_right, _TENTATIVE_COLOR, 1, smooth)
                continue
            color = track_color(track.track_id)
            cv2.rectangle(image, top_left, bottom_right, color, box_thickness, smooth)
            confidence = track.confidence if track.confidence is not None else 0.0
            label = f"{track_label(track.track_id, record.camera_id)} {confidence:.2f}"
            (label_width, label_height), label_baseline = cv2.getTextSize(
                label, font, scale, text_thickness
            )
            label_box_height = label_height + label_baseline + 2 * pad
            label_top = top_left[1] - label_box_height
            if label_top < header_height:
                label_top = top_left[1]  # no room above the box: draw inside it
            label_bottom_right = (top_left[0] + label_width + 2 * pad, label_top + label_box_height)
            cv2.rectangle(image, (top_left[0], label_top), label_bottom_right, color, -1)
            cv2.putText(
                image,
                label,
                (top_left[0] + pad, label_top + pad + label_height),
                font,
                scale,
                _text_color(color),
                text_thickness,
                smooth,
            )
            anchor = pixel(track.bottom_center.x, track.bottom_center.y)
            radius = max(3, round(base / 200))
            cv2.circle(image, anchor, radius, color, -1, smooth)
            cv2.circle(image, anchor, radius, _OUTLINE, 1, smooth)

        cv2.rectangle(image, (0, 0), (width - 1, header_height), _HEADER_BACKGROUND, -1)
        cv2.putText(
            image,
            header,
            (2 * pad, pad + header_text_height),
            font,
            scale,
            _HEADER_TEXT,
            text_thickness,
            smooth,
        )
        return image
