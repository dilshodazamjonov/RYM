"""Decoded frames and source metadata.

`VideoFrame.image` holds the decoder's pixel buffer (a BGR NumPy array for
OpenCV). It is typed `Any` so this module needs no vision library, and it is
never serialised: exports carry only frame identity, time and size.
"""

import math
import re
from dataclasses import dataclass
from typing import Any, Final, Literal

from pydantic import BaseModel, ConfigDict

from delever_visitors.domain.frame_observations import TimestampSource

SourceType = Literal["file", "webcam", "rtsp"]

_IDENTIFIER_PATTERN: Final = re.compile(r"^\S{1,256}$")


def require_identifier(name: str, value: str) -> str:
    """Validate a run or camera identifier (non-empty, no whitespace, <= 256 chars)."""
    if not _IDENTIFIER_PATTERN.fullmatch(value):
        raise ValueError(f"{name} must be 1-256 characters without whitespace")
    return value


@dataclass(frozen=True, slots=True)
class VideoFrame:
    """One decoded frame with its position on the run timeline."""

    run_id: str
    camera_id: str
    # 0-based index in decode order of the source (live: frames received this run).
    frame_index: int
    # Integer run-timeline milliseconds (see vision.timestamps).
    ts_ms: int
    ts_source: TimestampSource
    # Size of the original decoded frame, in pixels.
    width: int
    height: int
    image: Any


class SourceMetadata(BaseModel):
    """What the decoder *reports* about a source, before any frame is decoded.

    Unknown values are None, never guessed. Reported values can be wrong (some
    AVI/MPEG containers announce a handful of frames for a minute of video):
    they are only ever compared with what was actually decoded (`MetadataCheck`)
    and never used to stop decoding or to compute timestamps.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    camera_id: str
    source_type: SourceType
    # File path, "webcam:<index>" or the RTSP URL with credentials removed.
    source_label: str
    width: int | None
    height: int | None
    # Container/driver frame rate; may differ from the real rate of VFR footage.
    nominal_fps: float | None
    # Container header values (reported_duration_ms = frame count / nominal FPS).
    reported_frame_count: int | None
    reported_duration_ms: int | None
    backend: str | None = None


# --- Reported metadata versus observed decoding ---------------------------------------

FrameCountStatus = Literal["consistent", "exceeded", "short", "not_reported", "not_comparable"]

# Differences up to this many frames (or 1 %) are normal container rounding.
_FRAME_COUNT_MIN_TOLERANCE: Final = 2
_FRAME_COUNT_TOLERANCE_RATIO: Final = 0.01


def frame_count_tolerance(reported: int) -> int:
    return max(_FRAME_COUNT_MIN_TOLERANCE, math.ceil(reported * _FRAME_COUNT_TOLERANCE_RATIO))


def assess_frame_count(
    reported: int | None, decoded: int, *, reached_end: bool
) -> FrameCountStatus:
    """Compare a reported frame count with the frames decoded so far.

    * `exceeded`: more frames decoded than reported; the reported count and
      duration are unreliable (detectable before the end of the file).
    * `short`: the stream ended clearly before the reported count (truncated
      file or decode failure).
    * `not_comparable`: processing stopped before the end and nothing is wrong yet.
    """
    if reported is None:
        return "not_reported"
    tolerance = frame_count_tolerance(reported)
    if decoded > reported + tolerance:
        return "exceeded"
    if not reached_end:
        return "not_comparable"
    if decoded < reported - tolerance:
        return "short"
    return "consistent"


class MetadataCheck(BaseModel):
    """Reported container metadata next to what decoding actually observed."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    reported_frame_count: int | None
    reported_duration_ms: int | None
    frames_decoded: int
    # Span between the first and last decoded timestamps (video time, measured).
    decoded_span_ms: int | None
    reached_end_of_stream: bool
    frame_count_status: FrameCountStatus
    message: str


def check_metadata(
    metadata: SourceMetadata,
    *,
    frames_decoded: int,
    first_ts_ms: int | None,
    last_ts_ms: int | None,
    reached_end: bool,
) -> MetadataCheck:
    reported = metadata.reported_frame_count
    status = assess_frame_count(reported, frames_decoded, reached_end=reached_end)
    span = None if first_ts_ms is None or last_ts_ms is None else last_ts_ms - first_ts_ms
    messages: dict[FrameCountStatus, str] = {
        "consistent": "decoded frame count matches the reported count",
        "exceeded": (
            f"container reports {reported} frames ({metadata.reported_duration_ms} ms) but "
            f"{frames_decoded} were decoded; reported frame count and duration are unreliable"
        ),
        "short": (
            f"decoding ended after {frames_decoded} of {reported} reported frames "
            "(truncated file or decode failure)"
        ),
        "not_reported": "the source reports no frame count",
        "not_comparable": "processing stopped before the end of the stream; counts not compared",
    }
    return MetadataCheck(
        reported_frame_count=reported,
        reported_duration_ms=metadata.reported_duration_ms,
        frames_decoded=frames_decoded,
        decoded_span_ms=span,
        reached_end_of_stream=reached_end,
        frame_count_status=status,
        message=messages[status],
    )


def frame_size(image: Any) -> tuple[int, int] | None:
    """(width, height) from an array-like `shape` of (height, width[, channels])."""
    shape = getattr(image, "shape", None)
    if not isinstance(shape, tuple) or len(shape) < 2:
        return None
    height, width = shape[0], shape[1]
    if not isinstance(height, int) or not isinstance(width, int) or height < 1 or width < 1:
        return None
    return width, height
