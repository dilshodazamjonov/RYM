"""Recorded video files (MP4, AVI, MPG/MPEG, MOV, WebM, ...).

Whether a file can be decoded depends on the installed OpenCV/FFmpeg build,
not on its extension: the file is opened and its first frame decoded before
it is accepted (`probe()`), and failures name the file but never guess why.

Frames are decoded sequentially, one at a time, so memory use does not grow
with the length of the recording. Sampling decides which frames reach the
detector; frames before a start time are decoded and skipped (no seeking,
which is keyframe-dependent and would make results non-deterministic).

End of stream and container metadata
------------------------------------
Decoding always continues until the decoder stops returning frames; the
container's reported frame count and duration are never used to stop early,
to size buffers or to compute timestamps. They are only compared with what
was decoded (`vision.frames.assess_frame_count`):

* more frames decoded than reported: a warning as soon as it happens
  (reported count and duration are unreliable), `end_reason = "eof"`;
* the stream ends clearly short of the reported count: `end_reason =
  "ended_early"` (likely truncation or a decode failure; OpenCV reports
  end-of-file and decode failure the same way);
* otherwise `end_reason = "eof"`.
"""

import math
from collections.abc import Iterator
from pathlib import Path
from types import TracebackType
from typing import Any, Final, Literal, Self

from delever_visitors.core.errors import VideoDecodeError, VideoOpenError, VideoSourceNotFoundError
from delever_visitors.core.logging_config import get_logger
from delever_visitors.vision.frames import (
    SourceMetadata,
    VideoFrame,
    assess_frame_count,
    frame_count_tolerance,
    frame_size,
    require_identifier,
)
from delever_visitors.vision.sources.capture import (
    Capture,
    CaptureFactory,
    CaptureProperty,
    open_opencv_capture,
)
from delever_visitors.vision.timestamps import (
    RecordedTimestamper,
    TimestampMode,
    TimingStats,
    parse_nominal_fps,
)

EndReason = Literal["eof", "ended_early"]

_MAX_DIMENSION: Final = 16_384
_MAX_REPORTED_FRAMES: Final = 2**40

_logger = get_logger(__name__)


def _positive_int(value: float | None, upper: int) -> int | None:
    if value is None or not math.isfinite(value) or value < 1 or value > upper:
        return None
    return round(value)


class RecordedVideoSource:
    source_type: Final = "file"

    def __init__(
        self,
        path: Path,
        *,
        run_id: str,
        camera_id: str,
        timestamp_mode: TimestampMode = "auto",
        capture_factory: CaptureFactory = open_opencv_capture,
    ) -> None:
        self._path = path
        self._run_id = require_identifier("run_id", run_id)
        self._camera_id = require_identifier("camera_id", camera_id)
        self._timestamp_mode = timestamp_mode
        self._capture_factory = capture_factory
        self._capture: Capture | None = None
        self._metadata: SourceMetadata | None = None
        self._timestamper: RecordedTimestamper | None = None
        self._buffered: tuple[Any, float | None] | None = None
        self._next_index = 0
        self._closed = False
        self._frame_count_limit: int | None = None
        self.end_reason: EndReason | None = None
        self.warnings: list[str] = []

    # --- Lifecycle -------------------------------------------------------------------

    def open(self) -> SourceMetadata:
        """Open the file and read its metadata (idempotent)."""
        if self._metadata is not None:
            return self._metadata
        if self._closed:
            raise VideoOpenError("The source was already closed")
        if not self._path.exists():
            raise VideoSourceNotFoundError(f"Video file not found: {self._path}")
        if not self._path.is_file():
            raise VideoSourceNotFoundError(f"Not a regular file: {self._path}")

        capture = self._capture_factory(str(self._path))
        if not capture.is_opened():
            capture.release()
            raise VideoOpenError(
                f"Could not open {self._path.name}: the installed OpenCV/FFmpeg build "
                "does not support this file, its container or its codec"
            )
        self._capture = capture
        try:
            self._metadata = self._read_metadata(capture)
            fps = parse_nominal_fps(self._metadata.nominal_fps)
            self._timestamper = RecordedTimestamper(fps, self._timestamp_mode)
            reported = self._metadata.reported_frame_count
            if reported is not None:
                # Decoding past this index proves the reported count wrong.
                self._frame_count_limit = reported + frame_count_tolerance(reported)
        except BaseException:
            self.close()
            raise
        return self._metadata

    def close(self) -> None:
        """Release the decoder. Safe to call more than once."""
        self._closed = True
        self._buffered = None
        if self._capture is not None:
            capture, self._capture = self._capture, None
            capture.release()

    def __enter__(self) -> Self:
        self.open()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    # --- Properties ------------------------------------------------------------------

    @property
    def metadata(self) -> SourceMetadata:
        return self.open()

    @property
    def timing_stats(self) -> TimingStats | None:
        return None if self._timestamper is None else self._timestamper.stats

    @property
    def is_live(self) -> bool:
        return False

    @property
    def frames_decoded(self) -> int:
        """Frames yielded so far (the probe frame is counted once it is yielded)."""
        return self._next_index

    # --- Decoding --------------------------------------------------------------------

    def probe(self) -> VideoFrame:
        """Decode the first frame to prove the file is readable; it is not lost."""
        if self._next_index > 0 or self._buffered is not None:
            raise VideoDecodeError("probe() must be called before iterating frames")
        image, pts = self._read_raw()
        if image is None:
            raise VideoDecodeError(f"{self._path.name}: no frame could be decoded")
        self._buffered = (image, pts)
        return self._make_frame(0, image, pts, consume=False)

    def frames(self) -> Iterator[VideoFrame]:
        """Yield frames in decode order until the end of the file."""
        self.open()
        while True:
            if self._buffered is not None:
                (image, pts), self._buffered = self._buffered, None
            else:
                image, pts = self._read_raw()
            if image is None:
                self._finish()
                return
            yield self._make_frame(self._next_index, image, pts, consume=True)

    def _read_raw(self) -> tuple[Any, float | None]:
        capture = self._require_capture()
        try:
            ok, image = capture.read()
        except Exception as exc:  # decoder errors are backend-specific (cv2.error, ...)
            raise VideoDecodeError(
                f"{self._path.name}: decoding failed after frame {self._next_index - 1} "
                f"({type(exc).__name__})"
            ) from exc
        if not ok or image is None:
            return None, None
        return image, capture.get(CaptureProperty.POS_MSEC)

    def _make_frame(
        self, index: int, image: Any, pts: float | None, *, consume: bool
    ) -> VideoFrame:
        metadata = self.metadata
        size = frame_size(image)
        if size is None:
            if metadata.width is None or metadata.height is None:
                raise VideoDecodeError(f"{self._path.name}: frame {index} has unknown dimensions")
            size = (metadata.width, metadata.height)
        elif (metadata.width, metadata.height) not in ((None, None), size):
            self._warn_once(
                f"decoded frames are {size[0]}x{size[1]}, metadata says "
                f"{metadata.width}x{metadata.height}; using decoded size"
            )
        if not consume:
            # probe(): report the frame without advancing the timeline.
            return VideoFrame(self._run_id, self._camera_id, 0, 0, "pts", size[0], size[1], image)
        assert self._timestamper is not None
        ts_ms, ts_source = self._timestamper.timestamp(index, pts)
        self._next_index = index + 1
        if self._frame_count_limit is not None and self._next_index == self._frame_count_limit + 1:
            self._warn_once(
                f"decoded more frames than the {metadata.reported_frame_count} the container "
                f"reports ({metadata.reported_duration_ms} ms); reported frame count and "
                "duration are unreliable, decoding continues to the real end"
            )
        return VideoFrame(
            run_id=self._run_id,
            camera_id=self._camera_id,
            frame_index=index,
            ts_ms=ts_ms,
            ts_source=ts_source,
            width=size[0],
            height=size[1],
            image=image,
        )

    # --- Helpers ---------------------------------------------------------------------

    def _require_capture(self) -> Capture:
        if self._capture is None:
            raise VideoDecodeError("The source is not open")
        return self._capture

    def _read_metadata(self, capture: Capture) -> SourceMetadata:
        width = _positive_int(capture.get(CaptureProperty.FRAME_WIDTH), _MAX_DIMENSION)
        height = _positive_int(capture.get(CaptureProperty.FRAME_HEIGHT), _MAX_DIMENSION)
        raw_fps = capture.get(CaptureProperty.FPS)
        fps = parse_nominal_fps(raw_fps)
        if fps is None:
            self.warnings.append(
                "the source reports no usable frame rate; decoder timestamps are required"
            )
        frame_count = _positive_int(capture.get(CaptureProperty.FRAME_COUNT), _MAX_REPORTED_FRAMES)
        if width is None or height is None:
            self.warnings.append("the source reports no usable frame size; using decoded frames")
        duration_ms = (
            round(frame_count * 1000 / fps) if frame_count is not None and fps is not None else None
        )
        return SourceMetadata(
            camera_id=self._camera_id,
            source_type="file",
            source_label=str(self._path),
            width=width,
            height=height,
            nominal_fps=float(fps) if fps is not None else None,
            reported_frame_count=frame_count,
            reported_duration_ms=duration_ms,
            backend=capture.backend_name(),
        )

    def _finish(self) -> None:
        decoded = self._next_index
        if decoded == 0:
            raise VideoDecodeError(f"{self._path.name}: no frame could be decoded")
        reported = self.metadata.reported_frame_count
        status = assess_frame_count(reported, decoded, reached_end=True)
        if status == "short":
            self.end_reason = "ended_early"
            self._warn_once(
                f"decoding stopped after {decoded} of {reported} reported frames "
                "(truncated file or decode failure)"
            )
        else:
            self.end_reason = "eof"

    def _warn_once(self, message: str) -> None:
        if message not in self.warnings:
            self.warnings.append(message)
            _logger.warning("%s: %s", self._path.name, message)
