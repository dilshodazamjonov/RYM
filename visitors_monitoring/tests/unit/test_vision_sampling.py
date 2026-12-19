"""Timestamp-based frame sampling (pure Python)."""

from fractions import Fraction
from typing import Any

import pytest

from delever_visitors.vision.sampling import FrameSampler, SampleDecision, SamplingConfig
from delever_visitors.vision.timestamps import frame_time_ms


def timeline(fps: Fraction, frames: int) -> list[tuple[int, int]]:
    """(frame_index, ts_ms) pairs of a constant-rate source."""
    return [(index, frame_time_ms(index, fps)) for index in range(frames)]


def run(config: SamplingConfig, frames: list[tuple[int, int]]) -> tuple[list[int], FrameSampler]:
    """Processed frame indices, stopping like the pipeline does."""
    sampler = FrameSampler(config)
    processed: list[int] = []
    for index, ts_ms in frames:
        decision = sampler.decide(index, ts_ms)
        if decision is SampleDecision.STOP:
            break
        if decision is SampleDecision.PROCESS:
            processed.append(index)
    return processed, sampler


# --- Configuration --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "kwargs",
    [
        {"target_fps": 0.0},
        {"target_fps": -1.0},
        {"target_fps": float("nan")},
        {"target_fps": float("inf")},
        {"target_fps": 5000.0},
        {"start_ms": -1},
        {"end_ms": 0},
        {"start_ms": 5000, "end_ms": 5000},
        {"max_frames": 0},
        {"max_frames": True},
    ],
)
def test_invalid_configuration(kwargs: dict[str, Any]) -> None:
    with pytest.raises(ValueError):  # noqa: PT011 - messages differ per field
        SamplingConfig(**kwargs)


def test_default_target_is_ten_fps() -> None:
    assert SamplingConfig().target_fps == 10.0
    assert SamplingConfig().interval_ms == Fraction(100)


# --- Rates ------------------------------------------------------------------------------------


def test_every_frame() -> None:
    frames = timeline(Fraction(25), 50)

    processed, sampler = run(SamplingConfig(target_fps=None), frames)

    assert processed == list(range(50))
    assert sampler.skipped == 0


def test_lower_target_rate() -> None:
    processed, _ = run(SamplingConfig(target_fps=10.0), timeline(Fraction(25), 25))

    # 25 fps -> 10 fps over one second: slots at 0, 100, ..., 900 ms.
    assert processed == [0, 3, 5, 8, 10, 13, 15, 18, 20, 23]


def test_higher_target_than_source_processes_every_frame_once() -> None:
    processed, sampler = run(SamplingConfig(target_fps=60.0), timeline(Fraction(25), 30))

    assert processed == list(range(30))
    assert sampler.duplicates == 0


def test_fractional_source_rate() -> None:
    frames = timeline(Fraction(30000, 1001), 300)  # 29.97 fps, last frame at 9977 ms

    processed, _ = run(SamplingConfig(target_fps=10.0), frames)

    assert len(processed) == 100  # slots 0, 100, ..., 9900 ms
    processed_ts = [frames[index][1] for index in processed]
    assert processed_ts == sorted(set(processed_ts))


@pytest.mark.parametrize(
    ("source_fps", "target_fps"),
    [(Fraction(25), 10.0), (Fraction(30000, 1001), 10.0), (Fraction(30), 7.0), (Fraction(24), 2.5)],
)
def test_no_cumulative_drift_over_one_hour(source_fps: Fraction, target_fps: float) -> None:
    frames = timeline(source_fps, int(3600 * source_fps))

    processed, _ = run(SamplingConfig(target_fps=target_fps), frames)

    # Grid slots are exact: one hour yields the target count within one frame.
    assert abs(len(processed) - 3600 * target_fps) <= 1
    # Every processed frame is the first frame at or after its slot.
    interval = Fraction(1000) / Fraction(target_fps)
    for slot, index in enumerate(processed[:500]):
        ts = frames[index][1]
        assert ts >= slot * interval - 1  # 1 ms rounding of frame timestamps
        if index > 0:
            assert frames[index - 1][1] < slot * interval + 1


def test_non_integer_target_rate() -> None:
    processed, _ = run(SamplingConfig(target_fps=2.5), timeline(Fraction(25), 100))

    assert processed == [0, 10, 20, 30, 40, 50, 60, 70, 80, 90]


# --- Windows and limits ------------------------------------------------------------------------


def test_start_is_inclusive_and_end_exclusive() -> None:
    frames = timeline(Fraction(25), 100)  # 0 .. 3960 ms

    processed, _ = run(SamplingConfig(target_fps=None, start_ms=1000, end_ms=2000), frames)

    assert processed[0] == 25  # 1000 ms
    assert processed[-1] == 49  # 1960 ms; 2000 ms is excluded
    assert len(processed) == 25


def test_grid_starts_at_start_ms() -> None:
    frames = timeline(Fraction(25), 100)

    processed, _ = run(SamplingConfig(target_fps=5.0, start_ms=1000), frames)

    assert [frames[index][1] for index in processed[:3]] == [1000, 1200, 1400]


def test_end_ms_stops_processing() -> None:
    sampler = FrameSampler(SamplingConfig(target_fps=None, end_ms=80))

    decisions = [sampler.decide(index, ts) for index, ts in timeline(Fraction(25), 5)]

    assert decisions[:2] == [SampleDecision.PROCESS, SampleDecision.PROCESS]
    assert decisions[2] is SampleDecision.STOP


def test_max_frames() -> None:
    config = SamplingConfig(target_fps=None, max_frames=3)

    processed, sampler = run(config, timeline(Fraction(25), 10))

    assert processed == [0, 1, 2]
    assert sampler.processed == 3


# --- Duplicates ---------------------------------------------------------------------------------


def test_repeated_or_backwards_frames_are_never_processed_twice() -> None:
    frames = [(0, 0), (1, 40), (1, 40), (2, 80), (1, 40), (3, 80), (4, 160)]

    processed, sampler = run(SamplingConfig(target_fps=None), frames)

    assert processed == [0, 1, 2, 4]
    assert sampler.duplicates == 3


def test_last_processed_timestamp_is_exposed() -> None:
    sampler = FrameSampler(SamplingConfig(target_fps=10.0))
    for index, ts in timeline(Fraction(25), 6):
        sampler.decide(index, ts)

    # 25 fps frames 0..200 ms at 10 fps: processed at 0, 120 and 200 ms.
    assert sampler.last_processed_ts_ms == 200
