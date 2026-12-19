"""Timestamp-based frame sampling (which decoded frames reach the detector).

Source FPS and inference FPS are independent: sampling is decided from each
frame's run-timeline `ts_ms`, never from frame counts, so 25, 29.97 or
variable-rate footage are handled the same way.

Algorithm
---------
With a target rate R, sampling slots lie on a fixed grid
`origin + k * 1000 / R` ms (exact fractions; `origin` is the start time or
the first frame's timestamp). A frame is processed when its timestamp has
reached the next unfilled slot; the next slot is then the first grid point
strictly after that frame. Because slots come from the grid, not from the
previous frame, there is no cumulative drift; over a long run the processed
rate converges to min(R, source rate). When R exceeds the source rate every
frame is processed. Frames whose index or timestamp does not increase are
skipped as duplicates.

Elapsed time between processed observations is uneven (it follows the
source's frame grid). Stage 4 must use the `ts_ms` difference between
consecutive records, never `1 / R`.

Windows: `start_ms` is inclusive, `end_ms` exclusive; reaching `end_ms` or
`max_frames` ends processing (`SampleDecision.STOP`).
"""

import math
from dataclasses import dataclass
from enum import Enum
from fractions import Fraction
from typing import Final

DEFAULT_TARGET_FPS: Final = 10.0
MAX_TARGET_FPS: Final = 1000.0


class SampleDecision(Enum):
    PROCESS = "process"
    SKIP = "skip"
    STOP = "stop"


@dataclass(frozen=True, slots=True)
class SamplingConfig:
    """`target_fps=None` processes every frame."""

    target_fps: float | None = DEFAULT_TARGET_FPS
    start_ms: int | None = None
    end_ms: int | None = None
    max_frames: int | None = None

    def __post_init__(self) -> None:
        if self.target_fps is not None and (
            not math.isfinite(self.target_fps) or not 0 < self.target_fps <= MAX_TARGET_FPS
        ):
            raise ValueError(f"target_fps must be a finite number in (0, {MAX_TARGET_FPS:g}]")
        for name in ("start_ms", "end_ms", "max_frames"):
            value = getattr(self, name)
            if value is not None and (isinstance(value, bool) or not isinstance(value, int)):
                raise ValueError(f"{name} must be an integer")
        if self.start_ms is not None and self.start_ms < 0:
            raise ValueError("start_ms must be non-negative")
        if self.end_ms is not None and self.end_ms <= (self.start_ms or 0):
            raise ValueError("end_ms must be greater than start_ms (and than 0)")
        if self.max_frames is not None and self.max_frames < 1:
            raise ValueError("max_frames must be at least 1")

    @property
    def interval_ms(self) -> Fraction | None:
        """Exact grid spacing in milliseconds, or None for every frame."""
        if self.target_fps is None:
            return None
        return 1000 / Fraction(self.target_fps).limit_denominator(1001)


class FrameSampler:
    """Stateful sampling decisions for one source, in decode order."""

    def __init__(self, config: SamplingConfig) -> None:
        self.config = config
        self._interval = config.interval_ms
        self._grid_origin: int | None = None
        self._next_slot: Fraction | None = None
        self._last_index: int | None = None
        self._last_ts_ms: int | None = None
        self.processed = 0
        self.skipped = 0
        self.duplicates = 0
        self.last_processed_ts_ms: int | None = None

    def decide(self, frame_index: int, ts_ms: int) -> SampleDecision:
        config = self.config
        if config.max_frames is not None and self.processed >= config.max_frames:
            return SampleDecision.STOP
        if config.end_ms is not None and ts_ms >= config.end_ms:
            return SampleDecision.STOP

        if (self._last_index is not None and frame_index <= self._last_index) or (
            self._last_ts_ms is not None and ts_ms <= self._last_ts_ms
        ):
            self.duplicates += 1
            return self._skip()
        self._last_index, self._last_ts_ms = frame_index, ts_ms

        if config.start_ms is not None and ts_ms < config.start_ms:
            return self._skip()
        if self._interval is None:
            return self._process(ts_ms)

        if self._grid_origin is None:
            self._grid_origin = config.start_ms if config.start_ms is not None else ts_ms
            self._next_slot = Fraction(self._grid_origin)
        assert self._next_slot is not None
        if ts_ms < self._next_slot:
            return self._skip()
        slots_passed = math.floor((ts_ms - self._grid_origin) / self._interval)
        self._next_slot = self._grid_origin + (slots_passed + 1) * self._interval
        return self._process(ts_ms)

    def _process(self, ts_ms: int) -> SampleDecision:
        self.processed += 1
        self.last_processed_ts_ms = ts_ms
        return SampleDecision.PROCESS

    def _skip(self) -> SampleDecision:
        self.skipped += 1
        return SampleDecision.SKIP
