"""Tracker-independent tracking logic with fakes (no NumPy, OpenCV or Ultralytics).

Covers the configuration, the lifecycle bookkeeping (`TrackBook`), the replay
runner and its outputs, the annotated-video timing and CLI argument checks.
Algorithm behaviour (ByteTrack itself) is tested in tests/vision_integration.
"""

import hashlib
import json
from collections import Counter
from collections.abc import Sequence
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest

from delever_visitors.core.errors import OutputExistsError, TrackingError, TrackingInputError
from delever_visitors.core.settings import load_settings
from delever_visitors.domain.frame_observations import (
    FrameDetection,
    FrameObservationRecord,
    dump_frame_record,
)
from delever_visitors.domain.observations import BoundingBox
from delever_visitors.domain.tracks import (
    TrackedFrameRecord,
    TrackObservation,
    TrackSummary,
    parse_track_summary,
    parse_tracked_frame_record,
)
from delever_visitors.vision.frames import VideoFrame
from delever_visitors.vision.sampling import SamplingConfig
from delever_visitors.vision.tracking.annotate import (
    TrackingVideoWriter,
    TrackTrails,
    track_color,
    track_label,
)
from delever_visitors.vision.tracking.base import (
    ActiveTrackState,
    TrackEnd,
    TrackerStep,
    TrackState,
)
from delever_visitors.vision.tracking.config import TrackingConfig, validate_trail_ms
from delever_visitors.vision.tracking.export import TrackingPaths, counts_from
from delever_visitors.vision.tracking.lifecycle import TrackBook, duration_bucket
from delever_visitors.vision.tracking.run import ReplayJob, run_tracking_replay
from delever_visitors.vision.worker import (
    EXIT_INPUT,
    EXIT_USAGE,
    _tracking_image_size,
    build_parser,
    main,
)

MODEL = "fake-person@0123456789ab"


def detection(x: float, confidence: float = 0.9) -> FrameDetection:
    return FrameDetection(
        class_label="person",
        confidence=confidence,
        bbox=BoundingBox(x_min=x, y_min=0.2, x_max=x + 0.1, y_max=0.8),
        model_version=MODEL,
    )


def record(
    index: int,
    ts_ms: int,
    *detections: FrameDetection,
    camera_id: str = "G421",
    run_id: str = "det1",
) -> FrameObservationRecord:
    return FrameObservationRecord(
        run_id=run_id,
        camera_id=camera_id,
        frame_index=index,
        ts_ms=ts_ms,
        ts_source="pts",
        frame_width=1920,
        frame_height=1072,
        detections=detections,
    )


def new_book(*, include_predicted: bool = False) -> TrackBook:
    return TrackBook(
        run_id="trk1",
        camera_id="G421",
        config=TrackingConfig(),
        include_predicted=include_predicted,
    )


def observe(number: int, state: ActiveTrackState = "confirmed", index: int = 0) -> TrackState:
    return TrackState(number=number, state=state, detection_index=index)


def lost(number: int, box: tuple[float, float, float, float] | None = None) -> TrackState:
    return TrackState(number=number, state="lost", predicted_box=box)


def step(*tracks: TrackState, ended: Sequence[TrackEnd] = ()) -> TrackerStep:
    return TrackerStep(tracks=tracks, ended=tuple(ended))


TWO = (detection(0.1), detection(0.5))


# --- Configuration ------------------------------------------------------------------


def test_default_configuration_matches_the_stage_4a_baseline() -> None:
    config = TrackingConfig()

    assert config.high_threshold == 0.30
    assert config.low_threshold == 0.10
    assert config.new_track_threshold == 0.30
    assert config.lost_track_ms == 3_000
    assert config.is_high(0.30)
    assert not config.is_low(0.30)
    assert config.is_low(0.2)
    assert not config.is_low(0.10)  # ByteTrack: strictly above the low threshold


@pytest.mark.parametrize(
    "kwargs",
    [
        {"high_threshold": 0.0},
        {"high_threshold": 1.5},
        {"low_threshold": 0.4},  # above high
        {"new_track_threshold": 0.2},  # below high
        {"match_threshold": 0.0},
        {"low_threshold": float("nan")},
        {"lost_track_ms": 0},
        {"lost_track_ms": 1.5},
        {"lost_track_ms": True},
        {"lost_track_ms": 10_000_000},
    ],
)
def test_invalid_configuration_is_rejected(kwargs: dict[str, Any]) -> None:
    # The messages differ per case; each names the offending setting.
    with pytest.raises(ValueError):  # noqa: PT011
        TrackingConfig(**kwargs)


@pytest.mark.parametrize("value", [-1, 60_001, 2.0, False])
def test_invalid_trail_length_is_rejected(value: object) -> None:
    with pytest.raises(ValueError, match="trail length"):
        validate_trail_ms(value)


# --- TrackBook ---------------------------------------------------------------------------


def test_first_observation_creates_a_tentative_track() -> None:
    book = new_book()

    tracked, ended = book.apply(record(0, 0, detection(0.1)), step(observe(1, "tentative")))

    (track,) = tracked.tracks
    assert ended == []
    assert track.track_id == "G421-1"
    assert track.status == "tentative"
    assert track.position_source == "observed"
    assert track.observation_count == 1
    assert (track.first_observed_ts_ms, track.last_observed_ts_ms, track.age_ms) == (0, 0, 0)
    assert track.confidence == pytest.approx(0.9)
    assert tracked.source_run_id == "det1"
    assert tracked.run_id == "trk1"
    assert book.stats.tracks_created == 1
    assert book.stats.tracks_confirmed == 0


def test_lost_and_recovered_track_is_accounted_once() -> None:
    book = new_book()
    frames = [
        (record(0, 0, detection(0.10)), step(observe(1, "tentative"))),
        (record(3, 100, detection(0.11)), step(observe(1))),
        (record(6, 200), step(lost(1))),
        (record(9, 300), step(lost(1))),
        (record(12, 400, detection(0.13)), step(observe(1))),
    ]

    records = [book.apply(frame, tracker_step)[0] for frame, tracker_step in frames]
    (summary,) = book.finish()

    assert [len(r.tracks) for r in records] == [1, 1, 0, 0, 1]  # predictions not written
    assert records[4].tracks[0].observation_count == 3
    assert records[4].tracks[0].age_ms == 400
    assert summary.confirmed is True
    assert summary.end_reason == "run_ended"
    assert (summary.lost_episodes, summary.recoveries, summary.longest_gap_ms) == (1, 1, 300)
    assert (summary.first_observed_ts_ms, summary.last_observed_ts_ms) == (0, 400)
    assert (summary.first_frame_index, summary.last_frame_index) == (0, 12)
    assert summary.observation_count == 3
    stats = book.stats
    assert (stats.lost_episodes, stats.recoveries, stats.tracks_recovered) == (1, 1, 1)
    assert stats.tracks_lost_at_least_once == 1
    assert stats.ended_at_run_end == 1


def test_predicted_positions_are_written_only_on_request() -> None:
    book = new_book(include_predicted=True)
    book.apply(record(0, 0, detection(0.1)), step(observe(1)))

    tracked, _ = book.apply(record(3, 100), step(lost(1, (0.12, 0.2, 0.22, 0.8))))
    hidden, _ = book.apply(record(6, 200), step(lost(1, None)))

    (prediction,) = tracked.tracks
    assert prediction.position_source == "predicted"
    assert prediction.status == "lost"
    assert prediction.confidence is None
    assert prediction.observation_count == 1  # predictions are not observations
    assert prediction.last_observed_ts_ms == 0
    assert tracked.visible_confirmed == 0
    assert hidden.tracks == ()
    assert book.stats.predicted_entries == 1
    assert book.stats.observed_entries == 1


def test_low_confidence_observations_are_counted() -> None:
    book = new_book()
    book.apply(record(0, 0, detection(0.1)), step(observe(1)))
    book.apply(record(3, 100, detection(0.1, confidence=0.2)), step(observe(1)))

    (summary,) = book.finish()

    assert summary.low_confidence_observations == 1
    assert summary.mean_confidence == pytest.approx(0.55)
    assert book.stats.low_confidence_matches == 1


def test_ended_tracks_get_one_summary() -> None:
    book = new_book()
    book.apply(record(0, 0, detection(0.1)), step(observe(1, "tentative")))

    _, ended = book.apply(record(3, 100), step(ended=[TrackEnd(1, "unconfirmed")]))

    (summary,) = ended
    assert summary.track_id == "G421-1"
    assert summary.confirmed is False
    assert summary.end_reason == "unconfirmed"
    assert book.finish() == []
    assert book.stats.ended_unconfirmed == 1
    assert book.stats.tracks_confirmed == 0


def test_a_tentative_track_open_at_the_run_end_counts_as_unconfirmed() -> None:
    # Regression (Stage 4A verification): the report counted only tracks that
    # *ended* unconfirmed, so a tentative track in the last frame was missing.
    book = new_book()
    book.apply(record(0, 0, *TWO), step(observe(1), observe(2, "tentative", index=1)))
    book.finish()

    counts = counts_from(book.stats, active_at_end=book.stats.ended_at_run_end)

    assert counts.track_ids_created == 2
    assert counts.confirmed_track_ids == 1
    assert counts.unconfirmed_track_ids == 1
    assert counts.ended_unconfirmed == 0
    ends = (
        counts.ended_unconfirmed
        + counts.ended_expired
        + counts.ended_merged_duplicate
        + counts.active_at_end
    )
    assert ends == counts.track_ids_created


def test_duration_histogram_and_short_lived_tracks() -> None:
    book = new_book()
    both = step(observe(1), observe(2, index=1))
    book.apply(record(0, 0, *TWO), both)
    book.apply(record(3, 500, *TWO), both)
    book.apply(record(6, 600, detection(0.5)), step(observe(2), ended=[TrackEnd(1, "expired")]))
    book.apply(record(9, 7_000, detection(0.5)), step(observe(2)))
    book.finish()

    stats = book.stats
    assert stats.tracks_confirmed == 2
    assert stats.short_lived_confirmed == 1  # 500 ms
    assert stats.confirmed_duration_max_ms == 7_000
    assert stats.confirmed_duration_mean_ms == pytest.approx(3_750)
    assert stats.duration_buckets[duration_bucket(500)] == 1
    assert stats.duration_buckets[duration_bucket(7_000)] == 1
    assert stats.ended_expired == 1
    assert stats.gaps_longer_than_lost_track_ms == 1  # 600 -> 7000 ms


def test_visible_tracks_and_detection_bands() -> None:
    book = new_book()
    frame = record(
        0,
        0,
        detection(0.0, 0.05),
        detection(0.2, 0.10),
        detection(0.4, 0.2),
        detection(0.6, 0.3),
        detection(0.8, 0.9),
    )
    book.apply(frame, step(observe(1, index=3), observe(2, "tentative", index=4)))
    book.apply(record(3, 100), step(lost(1), ended=[TrackEnd(2, "unconfirmed")]))

    stats = book.stats
    assert (stats.detections_high, stats.detections_low, stats.detections_below_low) == (2, 1, 2)
    assert stats.min_detection_confidence == pytest.approx(0.05)
    assert stats.visible_confirmed_max == 1
    assert stats.mean_visible_confirmed == pytest.approx(0.5)
    assert stats.frames_without_detections == 1
    assert (stats.gap_ms_min, stats.gap_ms_max) == (100, 100)


def _apply_all(book: TrackBook, frames: list[tuple[FrameObservationRecord, TrackerStep]]) -> None:
    for frame, tracker_step in frames:
        book.apply(frame, tracker_step)


@pytest.mark.parametrize(
    ("frames", "message"),
    [
        (  # a number may not come back after its track ended
            [
                (record(0, 0, detection(0.1)), step(observe(1))),
                (record(3, 100), step(ended=[TrackEnd(1, "expired")])),
                (record(6, 200, detection(0.1)), step(observe(1))),
            ],
            "already used",
        ),
        (  # new numbers must increase
            [
                (record(0, 0, detection(0.1)), step(observe(2))),
                (record(3, 100, *TWO), step(observe(2), observe(1, index=1))),
            ],
            "already used",
        ),
        ([(record(0, 0, detection(0.1)), step(observe(1, index=1)))], "detection index"),
        ([(record(0, 0, detection(0.1)), step(observe(1), observe(2)))], "detection index"),
        ([(record(0, 0), step(lost(1)))], "without an observation"),
        (
            [
                (record(0, 0, detection(0.1)), step(observe(1))),
                (record(3, 100), step()),
            ],
            "did not report",
        ),
        (
            [
                (record(0, 0, detection(0.1)), step(observe(1))),
                (record(3, 100), step(TrackState(number=1, state="confirmed"))),
            ],
            "not observed",
        ),
        ([(record(0, 0), step(ended=[TrackEnd(4, "expired")]))], "unknown track"),
        (
            [(record(0, 0, detection(0.1)), step(TrackState(1, "lost", detection_index=0)))],
            "lost but matched",
        ),
        (
            [
                (record(0, 0, detection(0.1)), step(observe(1))),
                (record(3, 100, detection(0.1)), step(observe(1), observe(1))),
            ],
            "reported twice",
        ),
    ],
)
def test_tracker_invariants_are_enforced(
    frames: list[tuple[FrameObservationRecord, TrackerStep]], message: str
) -> None:
    with pytest.raises(TrackingError, match=message):
        _apply_all(new_book(), frames)


@pytest.mark.parametrize(
    ("second", "message"),
    [
        (record(3, 100, camera_id="G420"), "camera"),
        (record(3, 100, run_id="other"), "detection runs"),
        (record(3, 0), "increase"),
    ],
)
def test_frames_of_one_run_and_camera_only(second: FrameObservationRecord, message: str) -> None:
    book = new_book()
    book.apply(record(0, 0), step())

    with pytest.raises(TrackingError, match=message):
        book.apply(second, step())


# --- Replay with a fake tracker ------------------------------------------------------


class IndexTracker:
    """Fake tracker: detection i is always track i + 1 (confirmed); absent ones are lost."""

    implementation = "fake index tracker"

    def __init__(self, config: TrackingConfig, camera_id: str) -> None:
        self.config = config
        self.camera_id = camera_id
        self.active: set[int] = set()
        self.updates = 0

    def update(self, record: FrameObservationRecord) -> TrackerStep:
        self.updates += 1
        observed = {index + 1 for index in range(len(record.detections))}
        self.active |= observed
        states = [
            TrackState(number, "confirmed", detection_index=number - 1)
            for number in sorted(observed)
        ]
        states += [TrackState(number, "lost") for number in sorted(self.active - observed)]
        return TrackerStep(tracks=tuple(states))


class TrackerFactory:
    def __init__(self) -> None:
        self.created: list[IndexTracker] = []

    def __call__(self, config: TrackingConfig, camera_id: str) -> IndexTracker:
        tracker = IndexTracker(config, camera_id)
        self.created.append(tracker)
        return tracker


def write_observations(path: Path, records: Sequence[FrameObservationRecord]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(dump_frame_record(r) + "\n" for r in records), encoding="utf-8")
    return path


SCENE = [
    record(0, 0, *TWO),
    record(3, 100, detection(0.11)),
    record(6, 200),  # no detections: still a processed frame
    record(9, 300, detection(0.12), detection(0.52)),
    record(12, 400, detection(0.13)),
]


def replay_job(tmp_path: Path, observations: Path, **overrides: Any) -> ReplayJob:
    values: dict[str, Any] = {
        "run_id": "trk1",
        "observations": observations,
        "tracking": TrackingConfig(),
        "sampling": SamplingConfig(target_fps=None),
        "output_dir": tmp_path / "out",
    }
    values.update(overrides)
    return ReplayJob(**values)


def read_tracks(path: Path) -> list[TrackedFrameRecord]:
    return [parse_tracked_frame_record(line) for line in path.read_text("utf-8").splitlines()]


def read_summaries(path: Path) -> list[TrackSummary]:
    return [parse_track_summary(line) for line in path.read_text("utf-8").splitlines()]


def test_replay_writes_tracks_summaries_and_report(tmp_path: Path) -> None:
    observations = write_observations(tmp_path / "det.jsonl", SCENE)
    factory = TrackerFactory()

    report = run_tracking_replay(replay_job(tmp_path, observations), tracker_factory=factory)

    paths = TrackingPaths(tmp_path / "out", "trk1", "G421")
    frames = read_tracks(paths.frames)
    summaries = read_summaries(paths.summaries)
    assert report.status == "completed"
    assert report.end_reason == "eof"
    assert [(f.frame_index, f.ts_ms) for f in frames] == [(r.frame_index, r.ts_ms) for r in SCENE]
    assert [f.detection_count for f in frames] == [2, 1, 0, 2, 1]
    assert frames[2].tracks == ()  # empty frame kept; no predictions by default
    assert factory.created[0].updates == len(SCENE)  # empty frames advance the tracker
    assert [s.track_id for s in summaries] == ["G421-1", "G421-2"]
    assert all(s.end_reason == "run_ended" for s in summaries)
    assert report.counts.track_ids_created == 2
    assert report.counts.active_at_end == 2
    assert report.diagnostics.frames_processed == 5
    assert report.diagnostics.frames_without_detections == 1
    assert report.source.mode == "replay"
    assert report.source.source_run_id == "det1"
    assert report.source.records_read == 5
    digest = hashlib.sha256(observations.read_bytes()).hexdigest()
    assert report.source.observations_sha256 == digest
    assert "not visitors" in report.counts.note
    assert set(report.outputs) >= {"tracks", "track_summaries", "tracking_report"}
    written = json.loads(paths.report.read_text("utf-8"))
    assert written["status"] == "completed"
    assert not paths.frames_partial.exists()


def test_replay_of_identical_input_is_deterministic(tmp_path: Path) -> None:
    observations = write_observations(tmp_path / "det.jsonl", SCENE)

    for name in ("a", "b"):
        run_tracking_replay(
            replay_job(tmp_path, observations, output_dir=tmp_path / name),
            tracker_factory=TrackerFactory(),
        )

    first = TrackingPaths(tmp_path / "a", "trk1", "G421")
    second = TrackingPaths(tmp_path / "b", "trk1", "G421")
    assert first.frames.read_bytes() == second.frames.read_bytes()
    assert first.summaries.read_bytes() == second.summaries.read_bytes()


def test_each_run_gets_a_fresh_tracker_and_its_own_outputs(tmp_path: Path) -> None:
    observations = write_observations(tmp_path / "det.jsonl", SCENE)
    factory = TrackerFactory()

    for run_id in ("run_a", "run_b"):
        run_tracking_replay(
            replay_job(tmp_path, observations, run_id=run_id), tracker_factory=factory
        )

    assert len(factory.created) == 2
    for run_id in ("run_a", "run_b"):
        frames = read_tracks(TrackingPaths(tmp_path / "out", run_id, "G421").frames)
        assert frames[0].run_id == run_id
        assert [t.track_id for t in frames[0].tracks] == ["G421-1", "G421-2"]


def test_replay_window_and_resampling(tmp_path: Path) -> None:
    observations = write_observations(tmp_path / "det.jsonl", SCENE)
    sampling = SamplingConfig(target_fps=5.0, start_ms=100, end_ms=400)

    report = run_tracking_replay(
        replay_job(tmp_path, observations, sampling=sampling), tracker_factory=TrackerFactory()
    )

    frames = read_tracks(TrackingPaths(tmp_path / "out", "trk1", "G421").frames)
    assert [f.ts_ms for f in frames] == [100, 300]
    assert report.end_reason == "sampling_limit"
    assert report.source.records_skipped == 2  # 0 ms (before the start) and 200 ms (resampled)


def test_empty_observation_file(tmp_path: Path) -> None:
    observations = write_observations(tmp_path / "empty.jsonl", [])

    with pytest.raises(TrackingInputError, match="--camera-id"):
        run_tracking_replay(replay_job(tmp_path, observations), tracker_factory=TrackerFactory())

    report = run_tracking_replay(
        replay_job(tmp_path, observations, camera_id="G421"), tracker_factory=TrackerFactory()
    )
    paths = TrackingPaths(tmp_path / "out", "trk1", "G421")
    assert report.status == "completed"
    assert report.diagnostics.frames_processed == 0
    assert report.counts.track_ids_created == 0
    assert paths.frames.read_text("utf-8") == ""
    assert paths.summaries.read_text("utf-8") == ""


@pytest.mark.parametrize(
    ("records", "message"),
    [
        ([record(0, 0), record(3, 100, camera_id="G420")], "camera"),
        ([record(0, 0), record(3, 100, run_id="other")], "one detection run"),
        ([record(3, 100), record(0, 0)], "time order"),
        ([record(0, 0), record(3, 0)], "time order"),
    ],
)
def test_inconsistent_observations_fail_the_run(
    tmp_path: Path, records: list[FrameObservationRecord], message: str
) -> None:
    observations = write_observations(tmp_path / "det.jsonl", records)

    with pytest.raises(TrackingInputError, match=message):
        run_tracking_replay(replay_job(tmp_path, observations), tracker_factory=TrackerFactory())

    paths = TrackingPaths(tmp_path / "out", "trk1", "G421")
    report = json.loads(paths.report.read_text("utf-8"))
    assert report["status"] == "failed"
    assert paths.frames_partial.exists()
    assert not paths.frames.exists()


def test_invalid_lines_and_missing_files_are_input_errors(tmp_path: Path) -> None:
    broken = tmp_path / "broken.jsonl"
    broken.write_text('{"schema_version": "1.0"}\n', encoding="utf-8")

    with pytest.raises(TrackingInputError, match="line 1"):
        run_tracking_replay(replay_job(tmp_path, broken), tracker_factory=TrackerFactory())
    with pytest.raises(TrackingInputError, match="not found"):
        run_tracking_replay(
            replay_job(tmp_path, tmp_path / "missing.jsonl"), tracker_factory=TrackerFactory()
        )


def test_existing_outputs_are_kept_unless_overwriting(tmp_path: Path) -> None:
    observations = write_observations(tmp_path / "det.jsonl", SCENE)
    run_tracking_replay(replay_job(tmp_path, observations), tracker_factory=TrackerFactory())

    with pytest.raises(OutputExistsError):
        run_tracking_replay(replay_job(tmp_path, observations), tracker_factory=TrackerFactory())
    report = run_tracking_replay(
        replay_job(tmp_path, observations, overwrite=True), tracker_factory=TrackerFactory()
    )
    assert report.status == "completed"


def test_detection_report_provides_provenance(tmp_path: Path) -> None:
    out = tmp_path / "outputs"
    observations = write_observations(out / "observations" / "det1" / "G421.jsonl", SCENE)
    detection_report = out / "reports" / "det1" / "G421.json"
    detection_report.parent.mkdir(parents=True)
    inference = {
        "model_version": "yolo11n@0ebbc80d4a76",
        "confidence_threshold": 0.3,
        "image_size": 640,
        "device": "cpu",
    }
    detection_report.write_text(json.dumps({"inference": inference}), encoding="utf-8")

    report = run_tracking_replay(
        replay_job(tmp_path, observations, output_dir=out), tracker_factory=TrackerFactory()
    )

    assert report.source.detection_report == str(detection_report)
    assert report.source.model_version == "yolo11n@0ebbc80d4a76"
    assert report.source.detection_confidence_threshold == pytest.approx(0.3)
    assert report.source.detection_image_size == 640
    assert any("above the low association threshold" in w for w in report.warnings)


def test_replay_job_validates_annotation_arguments(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="--annotate needs --video"):
        replay_job(tmp_path, tmp_path / "x.jsonl", annotate=True)
    with pytest.raises(ValueError, match="only used to draw"):
        replay_job(tmp_path, tmp_path / "x.jsonl", video=tmp_path / "clip.avi")


# --- Annotated video (fake OpenCV) ----------------------------------------------------


# The fakes mirror OpenCV's camelCase API, hence the N802 exemptions.


class FakeImage:
    def copy(self) -> "FakeImage":
        return FakeImage()


class FakeVideoWriter:
    def __init__(self, path: str) -> None:
        Path(path).write_bytes(b"")
        self.frames = 0

    def isOpened(self) -> bool:  # noqa: N802
        return True

    def write(self, image: Any) -> None:
        self.frames += 1

    def release(self) -> None:
        pass


class FakeCv2:
    FONT_HERSHEY_SIMPLEX = 0
    LINE_AA = 16

    def __init__(self) -> None:
        self.writers: list[FakeVideoWriter] = []
        self.calls: Counter[str] = Counter()

    def VideoWriter_fourcc(self, *chars: str) -> int:  # noqa: N802
        return 0

    def VideoWriter(self, path: str, *args: Any) -> FakeVideoWriter:  # noqa: N802
        writer = FakeVideoWriter(path)
        self.writers.append(writer)
        return writer

    def getTextSize(self, text: str, *args: Any) -> tuple[tuple[int, int], int]:  # noqa: N802
        return (len(text) * 10, 12), 4

    def rectangle(self, *args: Any) -> None:
        self.calls["rectangle"] += 1

    def putText(self, *args: Any) -> None:  # noqa: N802
        self.calls["putText"] += 1

    def circle(self, *args: Any) -> None:
        self.calls["circle"] += 1

    def line(self, *args: Any) -> None:
        self.calls["line"] += 1


def tracked_frame(index: int, ts_ms: int, x: float) -> tuple[VideoFrame, TrackedFrameRecord]:
    box = BoundingBox(x_min=x, y_min=0.2, x_max=x + 0.1, y_max=0.8)
    track = TrackObservation.build(
        track_id="cam-1",
        status="confirmed",
        position_source="observed",
        bbox=box,
        confidence=0.9,
        ts_ms=ts_ms,
        first_observed_ts_ms=0,
        last_observed_ts_ms=ts_ms,
        observation_count=index + 1,
    )
    frame = VideoFrame("trk1", "cam", index * 3, ts_ms, "pts", 320, 240, image=FakeImage())
    tracked = TrackedFrameRecord(
        run_id="trk1",
        camera_id="cam",
        source_run_id="trk1",
        frame_index=index * 3,
        ts_ms=ts_ms,
        ts_source="pts",
        frame_width=320,
        frame_height=240,
        detection_count=1,
        tracks=(track,),
    )
    return frame, tracked


def new_writer(tmp_path: Path, cv2: FakeCv2) -> TrackingVideoWriter:
    return TrackingVideoWriter(
        tmp_path / "v.mp4",
        tmp_path / "v.partial.mp4",
        output_fps=Fraction(30),
        trail_ms=2_000,
        cv2_module=cv2,
    )


@pytest.mark.parametrize(("end_ts_ms", "expected"), [(1_000, 30), (None, 28)])
def test_annotated_video_keeps_the_recording_duration(
    tmp_path: Path, end_ts_ms: int | None, expected: int
) -> None:
    cv2 = FakeCv2()
    writer = new_writer(tmp_path, cv2)

    for index in range(10):  # 10 FPS processing of a 30 FPS source: 0 ... 900 ms
        writer.add(*tracked_frame(index, index * 100, 0.1 + index * 0.01))
    published = writer.close(completed=True, end_ts_ms=end_ts_ms)

    assert published == tmp_path / "v.mp4"
    assert cv2.writers[0].frames == writer.frames_written == expected
    assert cv2.calls["circle"] >= 10  # bottom-centre anchors
    assert cv2.calls["line"] >= 1  # trail


def test_annotated_video_rejects_a_mismatched_frame(tmp_path: Path) -> None:
    writer = new_writer(tmp_path, FakeCv2())
    frame, _ = tracked_frame(0, 0, 0.1)
    _, other = tracked_frame(1, 100, 0.1)

    with pytest.raises(ValueError, match="not the same frame"):
        writer.add(frame, other)


def test_trails_are_bounded_in_time() -> None:
    trails = TrackTrails(trail_ms=300)

    trails.update(0, {"a": (0, 0), "b": (5, 5)})
    for ts in range(100, 1_100, 100):
        trails.update(ts, {"a": (ts, ts)})

    assert [x for x, _ in trails.points("a")] == [700, 800, 900, 1_000]
    assert trails.points("b") == []
    assert len(trails) == 1


def test_track_colours_and_labels_are_stable() -> None:
    assert track_color("G421-17") == track_color("G421-17")
    assert all(0 <= channel <= 255 for channel in track_color("G421-3"))
    assert track_label("G421-17", "G421") == "#17"


# --- Command line ------------------------------------------------------------------

REPLAY_ARGS = ["track-replay", "--observations", "x.jsonl", "--run-id", "r1"]
TRACK_ARGS = ["track", "--video", "clip.avi", "--camera-id", "G421", "--run-id", "r1"]
TRACK_CPU = [*TRACK_ARGS, "--weights", "w.pt", "--device", "cpu", "--imgsz", "640"]


def test_detect_and_track_have_separate_defaults() -> None:
    parser = build_parser(load_settings())
    base = ["--video", "clip.avi", "--camera-id", "G421", "--run-id", "r1"]

    detect = parser.parse_args(["detect", *base])
    track = parser.parse_args(["track", *base])
    replay = parser.parse_args(REPLAY_ARGS)

    assert detect.conf == 0.30
    assert detect.imgsz == 640
    assert track.conf == 0.10
    assert track.imgsz is None  # resolved to 960 on every device
    assert track.track_high_thresh == 0.30
    assert track.track_low_thresh == 0.10
    assert track.new_track_thresh == 0.30
    assert track.lost_track_ms == 3_000
    assert replay.target_fps is None  # replay keeps every record by default


def test_track_uses_960_on_the_cpu_unless_imgsz_is_given() -> None:
    parser = build_parser(load_settings())

    default = parser.parse_args([*TRACK_ARGS, "--device", "cpu"])
    explicit = parser.parse_args([*TRACK_ARGS, "--device", "cpu", "--imgsz", "640"])

    assert _tracking_image_size(default) == (960, "default")
    assert _tracking_image_size(explicit) == (640, "explicit")


@pytest.mark.parametrize(
    ("argv", "code"),
    [
        ([*REPLAY_ARGS, "--annotate"], EXIT_USAGE),
        ([*REPLAY_ARGS, "--trail-ms", "500"], EXIT_USAGE),
        ([*REPLAY_ARGS, "--track-low-thresh", "0.5"], EXIT_USAGE),
        ([*REPLAY_ARGS, "--lost-track-ms", "100", "--target-fps", "10"], EXIT_USAGE),
        (REPLAY_ARGS, EXIT_INPUT),  # x.jsonl does not exist
        ([*TRACK_CPU, "--conf", "0.3"], EXIT_USAGE),  # above the low threshold
        ([*TRACK_CPU, "--lost-track-ms", "50"], EXIT_USAGE),  # below the 100 ms interval
    ],
)
def test_invalid_tracking_arguments(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, argv: list[str], code: int
) -> None:
    monkeypatch.chdir(tmp_path)

    assert main([*argv, "--output-dir", str(tmp_path / "out")]) == code
