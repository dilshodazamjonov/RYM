"""Optional annotated debug video (disabled by default, never opens a window).

Timeline preservation
---------------------
A video file has a constant frame rate, while processed frames are irregular
(sampling). Frames are therefore placed on a constant-rate output timeline
with "hold the latest frame": output slot k at `first_ts + k * 1000 / fps`
shows the newest processed frame whose `ts_ms` is not after that slot. The
debug video thus lasts as long as the processed source span and is neither
accelerated nor slowed. Use an output FPS at least as high as the processed
rate (the worker uses the source's nominal FPS when known) or some processed
frames will not get a slot of their own.

Limitations: variable-frame-rate footage is shown on a constant-rate grid
(timing is exact to one output frame). The `mp4v` codec depends on the
installed OpenCV build; if no writer can be opened, a clear error is raised.
Annotation draws on a copy, so source frames are never modified.
"""

import math
import os
from fractions import Fraction
from pathlib import Path
from typing import Any, Final

from delever_visitors.core.errors import VideoOpenError
from delever_visitors.domain.frame_observations import FrameObservationRecord
from delever_visitors.vision.frames import VideoFrame
from delever_visitors.vision.optional_deps import import_cv2

_BOX_COLOR: Final = (0, 200, 0)
_TEXT_COLOR: Final = (255, 255, 255)
_HEADER_BACKGROUND: Final = (0, 0, 0)


def format_video_time(ts_ms: int) -> str:
    """`HH:MM:SS.mmm` for an integer millisecond timestamp."""
    seconds, millis = divmod(ts_ms, 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}.{millis:03d}"


class TimelineScheduler:
    """How many constant-rate output slots each processed frame occupies."""

    def __init__(self, output_fps: Fraction) -> None:
        if output_fps <= 0:
            raise ValueError("output_fps must be positive")
        self._fps = output_fps
        self._origin_ms: int | None = None
        self._slots_written = 0

    def _slots_before(self, ts_ms: int) -> int:
        """Number of slots whose time is strictly before `ts_ms`."""
        assert self._origin_ms is not None
        return max(0, math.ceil(Fraction(ts_ms - self._origin_ms) * self._fps / 1000))

    def advance(self, ts_ms: int) -> int:
        """Slots the *previous* frame fills before a frame at `ts_ms` takes over."""
        if self._origin_ms is None:
            self._origin_ms = ts_ms
            return 0
        count = max(0, self._slots_before(ts_ms) - self._slots_written)
        self._slots_written += count
        return count

    def finish(self, end_ts_ms: int | None = None) -> int:
        """Slots for the last frame: up to `end_ts_ms` (exclusive), at least one."""
        if self._origin_ms is None:
            return 0
        target = self._slots_before(end_ts_ms) if end_ts_ms is not None else 0
        count = max(1, target - self._slots_written)
        self._slots_written += count
        return count


class AnnotatedVideoWriter:
    """Draws detections on copies of processed frames and writes an MP4."""

    def __init__(
        self, path: Path, partial_path: Path, *, output_fps: Fraction, cv2_module: Any = None
    ) -> None:
        self._path = path
        self._partial_path = partial_path
        self._fps = output_fps
        self._cv2: Any = cv2_module
        self._writer: Any = None
        self._size: tuple[int, int] | None = None
        self._scheduler = TimelineScheduler(output_fps)
        self._pending: Any = None
        self.frames_written = 0
        self.frames_size_mismatch = 0

    def add(self, frame: VideoFrame, record: FrameObservationRecord) -> None:
        if self._writer is None:
            self._open(frame.width, frame.height)
        if (frame.width, frame.height) != self._size:
            # A video file has one frame size; frames of another size are skipped.
            self.frames_size_mismatch += 1
            return
        annotated = self._annotate(frame, record)
        self._emit(self._pending, self._scheduler.advance(frame.ts_ms))
        self._pending = annotated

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

    def _open(self, width: int, height: int) -> None:
        cv2 = self._cv2 if self._cv2 is not None else import_cv2()
        self._cv2 = cv2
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

    def _annotate(self, frame: VideoFrame, record: FrameObservationRecord) -> Any:
        cv2 = self._cv2 if self._cv2 is not None else import_cv2()
        self._cv2 = cv2
        image = frame.image.copy()
        width, height = frame.width, frame.height
        thickness = max(1, round(min(width, height) / 360))
        scale = max(0.4, min(width, height) / 1200)
        for detection in record.detections:
            box = detection.bbox
            top_left = (round(box.x_min * (width - 1)), round(box.y_min * (height - 1)))
            bottom_right = (round(box.x_max * (width - 1)), round(box.y_max * (height - 1)))
            cv2.rectangle(image, top_left, bottom_right, _BOX_COLOR, thickness)
            label = f"{detection.class_label} {detection.confidence:.2f}"
            origin = (top_left[0], max(12, top_left[1] - 4))
            cv2.putText(
                image, label, origin, cv2.FONT_HERSHEY_SIMPLEX, scale, _BOX_COLOR, thickness
            )
        header = (
            f"{frame.camera_id}  frame {frame.frame_index}  "
            f"t={format_video_time(frame.ts_ms)} ({frame.ts_source})  "
            f"persons={len(record.detections)}"
        )
        cv2.rectangle(image, (0, 0), (width - 1, round(28 * scale / 0.6)), _HEADER_BACKGROUND, -1)
        header_origin = (6, round(20 * scale / 0.6))
        font = cv2.FONT_HERSHEY_SIMPLEX
        cv2.putText(image, header, header_origin, font, scale, _TEXT_COLOR, thickness)
        return image
