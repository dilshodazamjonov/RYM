"""Pipeline orchestration, JSONL export and the worker with fakes (no OpenCV, no model)."""

import json
import threading
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from fractions import Fraction
from pathlib import Path
from types import TracebackType
from typing import Any, Self

import pytest

from delever_visitors.core.errors import (
    DetectionError,
    InferenceDeviceError,
    ModelWeightsError,
    OutputExistsError,
)
from delever_visitors.domain.frame_observations import (
    FrameObservationRecord,
    parse_frame_record,
)
from delever_visitors.domain.observations import BoundingBox, DetectionObservation
from delever_visitors.vision.detection.yolo import DetectorConfig
from delever_visitors.vision.export.annotated import TimelineScheduler, format_video_time
from delever_visitors.vision.export.observations import (
    ObservationJsonlWriter,
    OutputPaths,
    safe_path_component,
)
from delever_visitors.vision.frames import SourceMetadata, VideoFrame
from delever_visitors.vision.pipeline import ProcessingPipeline
from delever_visitors.vision.sampling import FrameSampler, SamplingConfig
from delever_visitors.vision.timestamps import TimingStats
from delever_visitors.vision.worker import (
    EXIT_DEVICE,
    EXIT_FAILURE,
    EXIT_INPUT,
    EXIT_OUTPUT_EXISTS,
    EXIT_USAGE,
    DetectionJob,
    SourceSpec,
    exit_code_for,
    run_detection,
)

MODEL_VERSION = "fake-person@0123456789ab"


def make_frame(index: int, ts_ms: int) -> VideoFrame:
    return VideoFrame("demo1", "door", index, ts_ms, "pts", 640, 480, image=f"image-{index}")


class FakeSource:
    """Yields prepared frames; records cleanup; optionally fails mid-stream."""

    def __init__(
        self,
        frames: Sequence[VideoFrame],
        *,
        fail_after: int | None = None,
        reported_frame_count: int | None = -1,
    ) -> None:
        self._frames = list(frames)
        self._fail_after = fail_after
        # -1: report the true count; None: report nothing; else report this value.
        self._reported = len(self._frames) if reported_frame_count == -1 else reported_frame_count
        self.closed = 0
        self.yielded = 0
        self.end_reason: str | None = None
        self.warnings: list[str] = []
        self.is_live = False

    def open(self) -> SourceMetadata:
        return SourceMetadata(
            camera_id="door",
            source_type="file",
            source_label="synthetic",
            width=640,
            height=480,
            nominal_fps=25.0,
            reported_frame_count=self._reported,
            reported_duration_ms=None if self._reported is None else self._reported * 40,
        )

    @property
    def timing_stats(self) -> TimingStats:
        return TimingStats(mode="auto", frames=self.yielded, from_pts=self.yielded)

    def probe(self) -> VideoFrame:
        return self._frames[0]

    def frames(self) -> Iterator[VideoFrame]:
        for frame in self._frames:
            if self._fail_after is not None and self.yielded >= self._fail_after:
                raise RuntimeError("decoder failed")
            self.yielded += 1
            yield frame
        self.end_reason = "eof"

    def close(self) -> None:
        self.closed += 1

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


@dataclass
class FakeDetector:
    """One person on even frames, none on odd frames."""

    seen: list[int] = field(default_factory=list)
    fail_on: int | None = None
    rejected_detections: int = 0

    @property
    def model_version(self) -> str:
        return MODEL_VERSION

    def detect(
        self, frame: Any, *, camera_id: str, frame_id: int, ts_ms: int
    ) -> list[DetectionObservation]:
        if frame_id == self.fail_on:
            raise DetectionError(f"Inference failed on frame {frame_id}")
        self.seen.append(frame_id)
        if frame_id % 2:
            return []
        return [
            DetectionObservation(
                camera_id=camera_id,
                frame_id=frame_id,
                ts_ms=ts_ms,
                bbox=BoundingBox(x_min=0.1, y_min=0.2, x_max=0.3, y_max=0.9),
                class_name="person",
                confidence=0.8,
                model_version=MODEL_VERSION,
            )
        ]


class ListSink:
    def __init__(self) -> None:
        self.records: list[FrameObservationRecord] = []

    def write(self, record: FrameObservationRecord) -> None:
        self.records.append(record)


class StepClock:
    """Each call advances 5 ms, so timing statistics are deterministic."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        self.now += 0.005
        return self.now


def frames_25fps(count: int) -> list[VideoFrame]:
    return [make_frame(index, index * 40) for index in range(count)]


# --- Pipeline ----------------------------------------------------------------------------------


def test_processing_order_counters_and_records() -> None:
    sink, detector = ListSink(), FakeDetector()
    pipeline = ProcessingPipeline(
        run_id="demo1",
        source=FakeSource(frames_25fps(10)),
        sampler=FrameSampler(SamplingConfig(target_fps=10.0)),
        detector=detector,
        sink=sink,
        clock=StepClock(),
    )

    stats = pipeline.run()

    # 25 fps -> 10 fps: frames at 0, 120, 200, 320 ms.
    assert detector.seen == [0, 3, 5, 8]
    assert [record.frame_index for record in sink.records] == [0, 3, 5, 8]
    assert [record.ts_ms for record in sink.records] == [0, 120, 200, 320]
    assert stats.status == "completed"
    assert stats.frames_decoded == 10
    assert stats.frames_processed == 4
    assert stats.frames_skipped == 6
    assert stats.detections == 2  # frames 0 and 8
    assert stats.inference_calls == 4
    assert stats.inference_ms_mean == pytest.approx(5.0)
    assert stats.source_covered_ms == 360


def test_frames_without_detections_are_still_recorded() -> None:
    sink = ListSink()
    ProcessingPipeline(
        run_id="demo1",
        source=FakeSource([make_frame(1, 40)]),
        sampler=FrameSampler(SamplingConfig(target_fps=None)),
        detector=FakeDetector(),
        sink=sink,
    ).run()

    (record,) = sink.records
    assert record.detections == ()
    assert (record.frame_width, record.frame_height) == (640, 480)


def test_validation_without_detector_records_no_inference() -> None:
    sink = ListSink()
    stats = ProcessingPipeline(
        run_id="demo1",
        source=FakeSource(frames_25fps(5)),
        sampler=FrameSampler(SamplingConfig(target_fps=None)),
        sink=sink,
    ).run()

    assert stats.inference_calls == 0
    assert stats.frames_processed == 5
    assert all(record.detections == () for record in sink.records)


def test_sampler_stop_ends_the_run() -> None:
    stats = ProcessingPipeline(
        run_id="demo1",
        source=FakeSource(frames_25fps(100)),
        sampler=FrameSampler(SamplingConfig(target_fps=None, max_frames=3)),
        detector=FakeDetector(),
    ).run()

    assert stats.frames_processed == 3
    assert stats.stopped_by_sampler
    assert stats.status == "completed"


def test_cancellation_before_the_next_frame() -> None:
    cancel = threading.Event()
    detector = FakeDetector()

    def cancel_after_second(frame: VideoFrame, _decision: Any) -> None:
        if frame.frame_index == 1:
            cancel.set()

    stats = ProcessingPipeline(
        run_id="demo1",
        source=FakeSource(frames_25fps(10)),
        sampler=FrameSampler(SamplingConfig(target_fps=None)),
        detector=detector,
        cancel=cancel,
        on_frame=cancel_after_second,
    ).run()

    assert stats.status == "cancelled"
    assert detector.seen == [0, 1]


def test_failure_is_recorded_and_propagated() -> None:
    pipeline = ProcessingPipeline(
        run_id="demo1",
        source=FakeSource(frames_25fps(10)),
        sampler=FrameSampler(SamplingConfig(target_fps=None)),
        detector=FakeDetector(fail_on=4),
    )

    with pytest.raises(DetectionError):
        pipeline.run()

    assert pipeline.stats.status == "failed"
    assert pipeline.stats.frames_processed == 4
    assert "DetectionError" in (pipeline.stats.error or "")


# --- Records ------------------------------------------------------------------------------------


def test_record_round_trip_and_observation_expansion() -> None:
    observation = FakeDetector().detect(None, camera_id="door", frame_id=8, ts_ms=320)
    record = FrameObservationRecord.from_observations(
        run_id="demo1",
        camera_id="door",
        frame_index=8,
        ts_ms=320,
        ts_source="pts",
        frame_width=640,
        frame_height=480,
        observations=observation,
    )

    line = record.model_dump_json()
    parsed = parse_frame_record(line)

    assert parsed == record
    assert "image" not in json.loads(line)
    assert json.loads(line)["detections"][0]["class_label"] == "person"
    assert parsed.to_detection_observations() == observation


def test_record_rejects_observations_of_another_frame() -> None:
    observation = FakeDetector().detect(None, camera_id="door", frame_id=8, ts_ms=320)

    with pytest.raises(ValueError, match="does not belong"):
        FrameObservationRecord.from_observations(
            run_id="demo1",
            camera_id="door",
            frame_index=9,
            ts_ms=360,
            ts_source="pts",
            frame_width=640,
            frame_height=480,
            observations=observation,
        )


# --- Output paths and JSONL -----------------------------------------------------------------------


@pytest.mark.parametrize(
    "value", ["", "..", ".hidden", "a/b", "a\\b", "C:", "CON", "nul.txt", "x" * 129, "trail."]
)
def test_unsafe_path_components_are_rejected(value: str) -> None:
    with pytest.raises(ValueError, match="cannot be used in output paths"):
        safe_path_component("run_id", value)


def test_output_layout(tmp_path: Path) -> None:
    paths = OutputPaths.for_run(tmp_path, "demo1", "door")

    assert paths.observations == tmp_path / "observations" / "demo1" / "door.jsonl"
    assert paths.observations_partial.name == "door.jsonl.partial"
    assert paths.report == tmp_path / "reports" / "demo1" / "door.json"
    assert paths.annotated_video_partial.name == "door.annotated.partial.mp4"


def test_jsonl_is_published_only_when_finalized(tmp_path: Path) -> None:
    paths = OutputPaths.for_run(tmp_path, "demo1", "door")
    paths.prepare(overwrite=False)
    record = FrameObservationRecord(
        run_id="demo1",
        camera_id="door",
        frame_index=0,
        ts_ms=0,
        ts_source="pts",
        frame_width=640,
        frame_height=480,
    )

    with ObservationJsonlWriter(paths) as writer:
        writer.write(record)
        assert not paths.observations.exists()
        assert paths.observations_partial.exists()
        writer.finalize()

    assert paths.observations.exists()
    assert not paths.observations_partial.exists()
    assert parse_frame_record(paths.observations.read_text(encoding="utf-8").strip()) == record


def test_interrupted_writer_leaves_only_partial(tmp_path: Path) -> None:
    paths = OutputPaths.for_run(tmp_path, "demo1", "door")
    paths.prepare(overwrite=False)

    with pytest.raises(RuntimeError), ObservationJsonlWriter(paths):
        raise RuntimeError("crash")

    assert paths.observations_partial.exists()
    assert not paths.observations.exists()


def test_existing_outputs_are_protected(tmp_path: Path) -> None:
    paths = OutputPaths.for_run(tmp_path, "demo1", "door")
    paths.prepare(overwrite=False)
    paths.observations_partial.write_text("", encoding="utf-8")

    with pytest.raises(OutputExistsError, match="--overwrite"):
        paths.prepare(overwrite=False)

    paths.prepare(overwrite=True)
    assert not paths.observations_partial.exists()


# --- Worker ------------------------------------------------------------------------------------


def job(tmp_path: Path, **overrides: Any) -> DetectionJob:
    values: dict[str, Any] = {
        "run_id": "demo1",
        "camera_id": "door",
        "source": SourceSpec("file", str(tmp_path / "synthetic.mp4")),
        "sampling": SamplingConfig(target_fps=None),
        "detector": DetectorConfig(weights=tmp_path / "unused.pt", device="cpu"),
        "output_dir": tmp_path / "outputs",
    }
    values.update(overrides)
    return DetectionJob(**values)


def fixed_now() -> datetime:
    return datetime(2026, 12, 19, 12, 0, tzinfo=UTC)


def test_completed_run_writes_jsonl_and_report(tmp_path: Path) -> None:
    source = FakeSource(frames_25fps(6))

    report = run_detection(job(tmp_path), detector=FakeDetector(), source=source, utc_now=fixed_now)

    paths = OutputPaths.for_run(tmp_path / "outputs", "demo1", "door")
    lines = paths.observations.read_text(encoding="utf-8").splitlines()
    assert [parse_frame_record(line).frame_index for line in lines] == [0, 1, 2, 3, 4, 5]
    assert report.status == "completed"
    assert report.end_reason == "eof"
    assert report.processing.frames_processed == 6
    assert report.processing.raw_person_detections == 3
    assert report.inference is not None
    assert report.inference.model_version == MODEL_VERSION
    assert report.timeline.covered_ms == 200
    assert report.metadata_check.frame_count_status == "consistent"
    saved = json.loads(paths.report.read_text(encoding="utf-8"))
    assert saved["status"] == "completed"
    assert saved["schema_version"] == "1.1"
    assert source.closed == 1


def test_report_detection_statistics(tmp_path: Path) -> None:
    # FakeDetector: one person on even frames, none on odd frames.
    report = run_detection(
        job(tmp_path), detector=FakeDetector(), source=FakeSource(frames_25fps(5))
    )

    processing = report.processing
    assert processing.frames_processed == 5
    assert processing.raw_person_detections == 3  # frames 0, 2, 4
    assert processing.frames_with_detections == 3
    assert processing.frames_without_detections == 2
    assert processing.mean_detections_per_processed_frame == pytest.approx(0.6)
    assert processing.max_detections_in_one_frame == 1
    assert processing.inference_calls == 5
    assert processing.inference_ms_total >= 0
    assert "not a visitor count" in processing.raw_person_detections_note


def test_report_flags_understated_container_frame_count(tmp_path: Path) -> None:
    source = FakeSource(frames_25fps(50), reported_frame_count=17)

    report = run_detection(job(tmp_path), detector=FakeDetector(), source=source)

    check = report.metadata_check
    assert report.source.reported_frame_count == 17
    assert report.source.reported_duration_ms == 680
    assert check.frame_count_status == "exceeded"
    assert check.frames_decoded == 50
    assert check.decoded_span_ms == 1960
    assert "unreliable" in check.message
    assert report.processing.frames_processed == 50  # nothing was cut short


def test_report_without_reported_frame_count(tmp_path: Path) -> None:
    source = FakeSource(frames_25fps(3), reported_frame_count=None)

    report = run_detection(job(tmp_path), detector=FakeDetector(), source=source)

    assert report.metadata_check.frame_count_status == "not_reported"


def test_time_window_is_not_compared_with_frame_count(tmp_path: Path) -> None:
    sampling = SamplingConfig(target_fps=None, start_ms=40, end_ms=120)

    report = run_detection(
        job(tmp_path, sampling=sampling),
        detector=FakeDetector(),
        source=FakeSource(frames_25fps(50)),
    )

    assert report.end_reason == "sampling_limit"
    assert report.metadata_check.frame_count_status == "not_comparable"
    assert report.timeline.first_processed_ts_ms == 40
    assert report.timeline.last_processed_ts_ms == 80


def test_failed_run_keeps_partial_output_and_reports_failure(tmp_path: Path) -> None:
    source = FakeSource(frames_25fps(6), fail_after=3)

    with pytest.raises(RuntimeError, match="decoder failed"):
        run_detection(job(tmp_path), detector=FakeDetector(), source=source, utc_now=fixed_now)

    paths = OutputPaths.for_run(tmp_path / "outputs", "demo1", "door")
    assert not paths.observations.exists()
    assert len(paths.observations_partial.read_text(encoding="utf-8").splitlines()) == 3
    saved = json.loads(paths.report.read_text(encoding="utf-8"))
    assert saved["status"] == "failed"
    assert "decoder failed" in saved["error"]
    assert source.closed == 1


def test_cancelled_recording_is_not_published(tmp_path: Path) -> None:
    cancel = threading.Event()
    cancel.set()

    report = run_detection(
        job(tmp_path), detector=FakeDetector(), source=FakeSource(frames_25fps(3)), cancel=cancel
    )

    assert report.status == "cancelled"
    assert "observations_partial" in report.outputs


def test_second_run_refuses_to_overwrite(tmp_path: Path) -> None:
    run_detection(job(tmp_path), detector=FakeDetector(), source=FakeSource(frames_25fps(2)))

    with pytest.raises(OutputExistsError):
        run_detection(job(tmp_path), detector=FakeDetector(), source=FakeSource(frames_25fps(2)))

    report = run_detection(
        job(tmp_path, overwrite=True), detector=FakeDetector(), source=FakeSource(frames_25fps(4))
    )
    assert report.processing.frames_processed == 4


def test_exit_codes() -> None:
    assert exit_code_for(OutputExistsError("x")) == EXIT_OUTPUT_EXISTS
    assert exit_code_for(ValueError("bad id")) == EXIT_USAGE
    assert exit_code_for(ModelWeightsError("missing")) == EXIT_INPUT
    assert exit_code_for(InferenceDeviceError("no gpu")) == EXIT_DEVICE
    assert exit_code_for(DetectionError("boom")) == EXIT_FAILURE


# --- Annotated video timeline ---------------------------------------------------------------------


def test_timeline_scheduler_preserves_video_time() -> None:
    scheduler = TimelineScheduler(Fraction(10))  # 100 ms output slots

    counts = [scheduler.advance(ts) for ts in (0, 120, 200, 320)]
    last = scheduler.finish(400)

    # Slot 0 and 100 show the frame at 0 ms; the frame at 120 ms is superseded
    # before slot 200 (output rate below the processed rate); slots 200 and 300
    # show the frame at 200 ms; slot 400 shows the frame at 320 ms.
    assert counts == [0, 2, 0, 2]
    assert last == 1


def test_timeline_scheduler_matches_source_rate() -> None:
    scheduler = TimelineScheduler(Fraction(25))

    counts = [scheduler.advance(index * 40) for index in range(5)]

    assert counts == [0, 1, 1, 1, 1]  # one slot per frame, no speed change
    assert scheduler.finish(None) == 1


@pytest.mark.parametrize(
    ("ts_ms", "expected"),
    [
        (0, "00:00:00.000"),
        (76_000, "00:01:16.000"),
        (3_723_045, "01:02:03.045"),
    ],
)
def test_video_time_format(ts_ms: int, expected: str) -> None:
    assert format_video_time(ts_ms) == expected
