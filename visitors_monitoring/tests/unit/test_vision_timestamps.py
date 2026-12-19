"""Run-timeline timestamps for recorded and live frames (pure Python, no OpenCV)."""

from fractions import Fraction

import pytest

from delever_visitors.core.errors import TimestampError
from delever_visitors.vision.timestamps import (
    MonotonicTimeline,
    RecordedTimestamper,
    frame_time_ms,
    parse_nominal_fps,
)

NTSC = Fraction(30000, 1001)


# --- Nominal FPS -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("reported", "expected"),
    [
        (25.0, Fraction(25)),
        (30.0, Fraction(30)),
        (29.97002997002997, NTSC),
        (23.976023976023978, Fraction(24000, 1001)),
        (59.94005994005994, Fraction(60000, 1001)),
        (12.5, Fraction(25, 2)),
    ],
)
def test_fractional_frame_rates_are_exact(reported: float, expected: Fraction) -> None:
    assert parse_nominal_fps(reported) == expected


@pytest.mark.parametrize("reported", [None, 0.0, -25.0, float("nan"), float("inf"), 90_000.0])
def test_unusable_frame_rates_are_none(reported: float | None) -> None:
    assert parse_nominal_fps(reported) is None


# --- Index-based time ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("index", "fps", "expected"),
    [
        (0, Fraction(25), 0),
        (1, Fraction(25), 40),
        (250, Fraction(25), 10_000),
        (1, NTSC, 33),
        (3, NTSC, 100),
        (30, NTSC, 1001),
        (1, Fraction(30), 33),
        (2, Fraction(30), 67),
    ],
)
def test_frame_time(index: int, fps: Fraction, expected: int) -> None:
    assert frame_time_ms(index, fps) == expected


def test_index_time_has_no_cumulative_drift() -> None:
    # One hour of 29.97 fps video: the last frame lands exactly on the exact value.
    frames = 107_892
    assert frame_time_ms(frames, NTSC) == round(frames * 1001 / 30)
    assert frame_time_ms(frames, NTSC) == 3_599_996


def test_negative_index_is_rejected() -> None:
    with pytest.raises(ValueError, match="non-negative"):
        frame_time_ms(-1, Fraction(25))


# --- Recorded timestamps ---------------------------------------------------------------------


def stamp(timestamper: RecordedTimestamper, pts: list[float | None]) -> list[tuple[int, str]]:
    return [timestamper.timestamp(index, value) for index, value in enumerate(pts)]


def test_valid_pts_are_used_and_rounded() -> None:
    timestamper = RecordedTimestamper(Fraction(25))

    result = stamp(timestamper, [0.0, 40.0, 80.4, 119.6])

    assert result == [(0, "pts"), (40, "pts"), (80, "pts"), (120, "pts")]
    assert timestamper.stats.quality == "exact"


def test_first_frame_pts_defines_the_origin() -> None:
    # e.g. an MPEG transport stream whose first frame is at 1.4 s.
    timestamper = RecordedTimestamper(Fraction(25))

    result = stamp(timestamper, [1400.0, 1440.0, 1480.0])

    assert [ts for ts, _ in result] == [0, 40, 80]


def test_missing_pts_fall_back_to_frame_index() -> None:
    timestamper = RecordedTimestamper(Fraction(25))

    result = stamp(timestamper, [0.0, None, float("nan"), -5.0, 160.0])

    assert [ts for ts, _ in result] == [0, 40, 80, 120, 160]
    assert [source for _, source in result] == ["pts", "fallback", "fallback", "fallback", "pts"]
    assert timestamper.stats.missing_pts == 3
    assert timestamper.stats.fallbacks == 3
    assert timestamper.stats.quality == "degraded"


def test_repeated_pts_fall_back() -> None:
    # Some OpenCV builds report 0 ms for the first two frames.
    timestamper = RecordedTimestamper(Fraction(25))

    result = stamp(timestamper, [0.0, 0.0, 80.0])

    assert result == [(0, "pts"), (40, "fallback"), (80, "pts")]
    assert timestamper.stats.non_increasing_pts == 1


def test_decreasing_pts_never_move_time_backwards() -> None:
    timestamper = RecordedTimestamper(Fraction(25))

    result = stamp(timestamper, [0.0, 40.0, 400.0, 120.0, 440.0])

    timestamps = [ts for ts, _ in result]
    assert timestamps == sorted(set(timestamps))  # strictly increasing
    assert result[3][1] == "fallback"
    assert timestamper.stats.adjusted_for_monotonicity >= 1


def test_without_fps_a_missing_pts_is_an_error_not_a_guess() -> None:
    timestamper = RecordedTimestamper(None)
    timestamper.timestamp(0, 0.0)

    with pytest.raises(TimestampError, match="refusing to guess"):
        timestamper.timestamp(1, None)


def test_without_fps_valid_pts_still_work() -> None:
    timestamper = RecordedTimestamper(None)

    assert stamp(timestamper, [0.0, 41.7, 83.4]) == [(0, "pts"), (42, "pts"), (83, "pts")]


def test_frame_index_mode_ignores_pts() -> None:
    timestamper = RecordedTimestamper(NTSC, mode="frame_index")

    result = stamp(timestamper, [999.0, None, 5.0, 100.0])

    assert [ts for ts, _ in result] == [0, 33, 67, 100]
    assert {source for _, source in result} == {"frame_index"}
    assert timestamper.stats.quality == "frame_index"


def test_frame_index_mode_requires_fps() -> None:
    with pytest.raises(TimestampError, match="frame_index"):
        RecordedTimestamper(None, mode="frame_index")


def test_rare_fallbacks_count_as_mostly_exact() -> None:
    timestamper = RecordedTimestamper(Fraction(25))
    pts: list[float | None] = [index * 40.0 for index in range(200)]
    pts[1] = 0.0  # one repeated value

    stamp(timestamper, pts)

    assert timestamper.stats.fallbacks == 1
    assert timestamper.stats.quality == "mostly_exact"


def test_timestamps_do_not_depend_on_processing_speed() -> None:
    # The same decoder output always yields the same timeline, however long
    # each frame took to process (no wall clock is involved).
    pts: list[float | None] = [0.0, 40.0, None, 120.0, 160.0]
    first = stamp(RecordedTimestamper(Fraction(25)), pts)
    second = stamp(RecordedTimestamper(Fraction(25)), pts)

    assert first == second


# --- Live timeline ---------------------------------------------------------------------------


class FakeClock:
    def __init__(self, start_ns: int = 5_000_000_000) -> None:
        self.now_ns = start_ns

    def __call__(self) -> int:
        return self.now_ns

    def advance_ms(self, milliseconds: float) -> None:
        self.now_ns += int(milliseconds * 1_000_000)


def test_live_time_is_monotonic_elapsed_milliseconds() -> None:
    clock = FakeClock()
    timeline = MonotonicTimeline(clock)
    timeline.start()

    clock.advance_ms(40)
    first = timeline.timestamp()
    clock.advance_ms(1000.9)
    second = timeline.timestamp()

    assert (first, second) == (40, 1040)
    assert timeline.stats.quality == "monotonic"


def test_live_timeline_is_not_reset_by_restart() -> None:
    clock = FakeClock()
    timeline = MonotonicTimeline(clock)
    timeline.start()
    clock.advance_ms(5000)
    timeline.start()  # e.g. after a reconnect

    assert timeline.timestamp() == 5000


def test_live_timestamps_stay_strictly_increasing() -> None:
    clock = FakeClock()
    timeline = MonotonicTimeline(clock)
    timeline.start()

    values = [timeline.timestamp() for _ in range(3)]  # clock does not move

    assert values == [0, 1, 2]
    assert timeline.stats.adjusted_for_monotonicity == 2
