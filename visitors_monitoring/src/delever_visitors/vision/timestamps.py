"""Run-timeline timestamps for decoded frames (integer milliseconds).

Recorded files
--------------
`ts_ms` is milliseconds from the start of the recording, independent of how
fast the file is processed or played back.

* `auto` mode (default) uses the decoder's presentation timestamp (PTS; with
  OpenCV, `CAP_PROP_POS_MSEC` read right after `read()`), normalised so the
  first decoded frame starts the timeline: if frame 0 carries a valid PTS P0,
  every timestamp is `PTS - P0`; otherwise PTS values are used as reported.
* A PTS is rejected when it is missing, not finite, negative, or not strictly
  greater than the previous frame's timestamp (repeated or decreasing). The
  frame then gets the *fallback* time `round(frame_index * 1000 / nominal_fps)`,
  computed with exact fractions from the original index (no accumulated
  drift), bumped to previous + 1 ms if needed to stay strictly increasing.
  Fallbacks are counted and reported as degraded timing.
* `frame_index` mode uses that formula for every frame. Suitable only for
  constant-frame-rate footage.
* Without a usable nominal FPS, a frame without a valid PTS raises
  `TimestampError` instead of guessing a frame rate.

Live sources
------------
`MonotonicTimeline` measures elapsed time since the run started with a
monotonic clock (immune to wall-clock jumps). The origin is fixed once, so
reconnecting a camera never restarts the timeline. UTC wall time is recorded
separately (run start) and never mixed into `ts_ms`.
"""

import math
import time
from collections.abc import Callable
from dataclasses import dataclass
from fractions import Fraction
from typing import Final, Literal

from delever_visitors.core.errors import TimestampError
from delever_visitors.domain.frame_observations import TimestampSource

TimestampMode = Literal["auto", "frame_index"]
TimingQuality = Literal["exact", "mostly_exact", "degraded", "frame_index", "monotonic", "none"]

MAX_PLAUSIBLE_FPS: Final = 1000.0
# FPS values are approximated by fractions with denominators up to 1001, which
# represents NTSC rates exactly (30000/1001, 24000/1001, 60000/1001).
_FPS_MAX_DENOMINATOR: Final = 1001
# At most this share of fallback frames still counts as "mostly_exact".
_MOSTLY_EXACT_FALLBACK_RATIO: Final = 0.01


def parse_nominal_fps(value: float | None) -> Fraction | None:
    """Validate a decoder-reported frame rate; None when missing or implausible."""
    if value is None or not math.isfinite(value) or value <= 0 or value > MAX_PLAUSIBLE_FPS:
        return None
    return Fraction(value).limit_denominator(_FPS_MAX_DENOMINATOR)


def frame_time_ms(frame_index: int, fps: Fraction) -> int:
    """Time of `frame_index` on a constant-rate grid, rounded half up, exact arithmetic."""
    if frame_index < 0:
        raise ValueError("frame_index must be non-negative")
    numerator = frame_index * 1000 * fps.denominator
    return (2 * numerator + fps.numerator) // (2 * fps.numerator)


def _round_ms(value: float) -> int:
    return math.floor(value + 0.5)


@dataclass
class TimingStats:
    """How the timestamps of one source were obtained."""

    mode: str
    frames: int = 0
    from_pts: int = 0
    from_frame_index: int = 0
    from_monotonic_clock: int = 0
    fallbacks: int = 0
    missing_pts: int = 0
    non_increasing_pts: int = 0
    adjusted_for_monotonicity: int = 0

    @property
    def quality(self) -> TimingQuality:
        if self.frames == 0:
            return "none"
        if self.from_monotonic_clock:
            return "monotonic"
        if self.mode == "frame_index":
            return "frame_index"
        if self.fallbacks == 0:
            return "exact"
        if self.fallbacks / self.frames <= _MOSTLY_EXACT_FALLBACK_RATIO:
            return "mostly_exact"
        return "degraded"


class RecordedTimestamper:
    """Assigns strictly increasing recording-relative timestamps to decoded frames."""

    def __init__(self, nominal_fps: Fraction | None, mode: TimestampMode = "auto") -> None:
        if mode == "frame_index" and nominal_fps is None:
            raise TimestampError(
                "Timestamp mode 'frame_index' needs a nominal frame rate, "
                "but the source reports none; use mode 'auto'"
            )
        self._fps = nominal_fps
        self._mode = mode
        self._origin_ms: float | None = None
        self._previous_ms: int | None = None
        self.stats = TimingStats(mode=mode)

    @property
    def nominal_fps(self) -> Fraction | None:
        return self._fps

    def timestamp(self, frame_index: int, pts_ms: float | None) -> tuple[int, TimestampSource]:
        """Timestamp for the frame at `frame_index` (decode order) with decoder PTS."""
        self.stats.frames += 1
        if self._mode == "frame_index":
            assert self._fps is not None  # checked in __init__
            self.stats.from_frame_index += 1
            return self._commit(frame_time_ms(frame_index, self._fps), "frame_index")

        candidate = self._normalised_pts(frame_index, pts_ms)
        if candidate is not None and (self._previous_ms is None or candidate > self._previous_ms):
            self.stats.from_pts += 1
            return self._commit(candidate, "pts")

        if candidate is None:
            self.stats.missing_pts += 1
        else:
            self.stats.non_increasing_pts += 1
        if self._fps is None:
            raise TimestampError(
                f"Frame {frame_index} has no usable decoder timestamp and the source "
                "reports no frame rate; refusing to guess its time"
            )
        self.stats.fallbacks += 1
        return self._commit(frame_time_ms(frame_index, self._fps), "fallback")

    def _normalised_pts(self, frame_index: int, pts_ms: float | None) -> int | None:
        if pts_ms is None or not math.isfinite(pts_ms) or pts_ms < 0:
            return None
        if self._origin_ms is None:
            # Only the first decoded frame defines the origin; later frames
            # never shift it (that would move already-emitted timestamps).
            self._origin_ms = pts_ms if frame_index == 0 else 0.0
        value = _round_ms(pts_ms - self._origin_ms)
        return value if value >= 0 else None

    def _commit(self, ts_ms: int, source: TimestampSource) -> tuple[int, TimestampSource]:
        if self._previous_ms is not None and ts_ms <= self._previous_ms:
            ts_ms = self._previous_ms + 1
            self.stats.adjusted_for_monotonicity += 1
        self._previous_ms = ts_ms
        return ts_ms, source


class MonotonicTimeline:
    """Elapsed run time for live sources, from a monotonic nanosecond clock."""

    def __init__(self, clock_ns: Callable[[], int] = time.monotonic_ns) -> None:
        self._clock_ns = clock_ns
        self._origin_ns: int | None = None
        self._previous_ms: int | None = None
        self.stats = TimingStats(mode="monotonic")

    @property
    def started(self) -> bool:
        return self._origin_ns is not None

    def start(self) -> None:
        """Fix the run origin. Calling it again (e.g. after a reconnect) changes nothing."""
        if self._origin_ns is None:
            self._origin_ns = self._clock_ns()

    def timestamp(self) -> int:
        """Elapsed milliseconds since `start()`, strictly increasing."""
        self.start()
        assert self._origin_ns is not None
        elapsed = (self._clock_ns() - self._origin_ns) // 1_000_000
        self.stats.frames += 1
        self.stats.from_monotonic_clock += 1
        if self._previous_ms is not None and elapsed <= self._previous_ms:
            elapsed = self._previous_ms + 1
            self.stats.adjusted_for_monotonicity += 1
        self._previous_ms = elapsed
        return elapsed
