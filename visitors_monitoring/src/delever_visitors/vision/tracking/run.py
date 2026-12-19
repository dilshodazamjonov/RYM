"""Tracking runs: observation replay and direct video tracking, sharing one stage.

* **Replay** (`run_tracking_replay`) reads an existing observation JSONL
  (written by `detect` or `track`) and tracks it without loading a model.
  Original frame indices, timestamps and frame sizes are kept; every record,
  including frames without detections, advances the tracker. An optional
  `--video` (the recording the observations came from) is decoded only to
  draw the annotated video, and must match the records frame by frame.
* **Direct video** (`run_tracking_video`) runs the existing detection pipeline
  (`worker.run_detection`: source, timestamps, sampler, YOLO, observation
  export) and hands each processed frame to the same `TrackingStage`. The
  detection outputs are kept, so the run can later be replayed with other
  tracking settings without inference.

One tracker per run and camera; nothing is shared between runs.
"""

import hashlib
import json
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from pydantic import ValidationError

from delever_visitors.core.errors import TrackingInputError
from delever_visitors.core.logging_config import get_logger
from delever_visitors.domain.frame_observations import FrameObservationRecord, parse_frame_record
from delever_visitors.domain.observations import Detector
from delever_visitors.domain.tracks import (
    TrackedFrameRecord,
    dump_track_summary,
    dump_tracked_frame_record,
)
from delever_visitors.vision.export.observations import AtomicJsonlWriter
from delever_visitors.vision.export.report import RunReport, RunStatus, SamplingSummary
from delever_visitors.vision.frames import SourceMetadata, VideoFrame
from delever_visitors.vision.sampling import FrameSampler, SampleDecision, SamplingConfig
from delever_visitors.vision.sources.recorded import RecordedVideoSource
from delever_visitors.vision.timestamps import TimestampMode
from delever_visitors.vision.tracking.annotate import TrackingVideoWriter
from delever_visitors.vision.tracking.base import Tracker
from delever_visitors.vision.tracking.bytetrack import ByteTrackTracker
from delever_visitors.vision.tracking.config import (
    DEFAULT_TRAIL_MS,
    ImageSizeSource,
    TrackingConfig,
)
from delever_visitors.vision.tracking.export import (
    TrackingParameters,
    TrackingPaths,
    TrackingReport,
    TrackingSource,
    counts_from,
    diagnostics_from,
    durations_from,
    performance_from,
    write_tracking_report,
)
from delever_visitors.vision.tracking.lifecycle import TrackBook, TrackingStats
from delever_visitors.vision.worker import (
    DetectionJob,
    VideoSource,
    annotation_fps,
    run_detection,
)

_logger = get_logger(__name__)

TrackerFactory = Callable[[TrackingConfig, str], Tracker]

_HASH_CHUNK: Final = 1 << 20


def bytetrack_factory(config: TrackingConfig, camera_id: str) -> Tracker:
    return ByteTrackTracker(config, camera_id=camera_id)


# --- Shared stage --------------------------------------------------------------------


class TrackingStage:
    """Tracks one run and camera and writes its outputs (replay and video alike).

    Lifecycle: `start` (creates the `.partial` outputs), then `process` or
    `add` per processed frame in timeline order, then `close` exactly once.
    """

    def __init__(
        self,
        *,
        run_id: str,
        camera_id: str,
        tracker: Tracker,
        config: TrackingConfig,
        paths: TrackingPaths,
        overwrite: bool = False,
        include_predicted: bool = False,
        annotate: bool = False,
        trail_ms: int = DEFAULT_TRAIL_MS,
        sampling: SamplingConfig | None = None,
        cv2_module: Any = None,
        clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        self.book = TrackBook(
            run_id=run_id, camera_id=camera_id, config=config, include_predicted=include_predicted
        )
        self.tracker = tracker
        self._paths = paths
        self._overwrite = overwrite
        self._annotate = annotate
        self._trail_ms = trail_ms
        self._sampling = sampling
        self._cv2 = cv2_module
        self._clock = clock
        self._frames = AtomicJsonlWriter(paths.frames, paths.frames_partial)
        self._summaries = AtomicJsonlWriter(paths.summaries, paths.summaries_partial)
        self.video: TrackingVideoWriter | None = None
        self.started = False
        self.closed = False

    @property
    def stats(self) -> TrackingStats:
        return self.book.stats

    def start(self, metadata: SourceMetadata | None) -> None:
        """Create the outputs; called once the inputs are open (and the model is loaded)."""
        if self.started:
            raise RuntimeError("TrackingStage.start() was already called")
        if self._annotate and metadata is None:
            raise ValueError("an annotated tracking video needs the source video")
        self._paths.prepare(overwrite=self._overwrite)
        self._frames.open()
        self._summaries.open()
        if self._annotate and metadata is not None:
            self.video = TrackingVideoWriter(
                self._paths.annotated_video,
                self._paths.annotated_video_partial,
                output_fps=annotation_fps(metadata, self._sampling),
                trail_ms=self._trail_ms,
                cv2_module=self._cv2,
            )
        self.started = True

    def add(self, frame: VideoFrame, record: FrameObservationRecord) -> None:
        """Track the frame's detections and draw the result (frame-consumer hook)."""
        tracked = self.process(record)
        if self.video is not None:
            self.video.add(frame, tracked)

    def process(self, record: FrameObservationRecord) -> TrackedFrameRecord:
        if not self.started or self.closed:
            raise RuntimeError("TrackingStage is not running")
        before = self._clock()
        step = self.tracker.update(record)
        tracked, ended = self.book.apply(record, step)
        self.book.stats.record_tracking_time((self._clock() - before) * 1000.0)
        self._frames.write(dump_tracked_frame_record(tracked))
        for summary in ended:
            self._summaries.write(dump_track_summary(summary))
        return tracked

    def close(self, *, completed: bool, end_ts_ms: int | None) -> dict[str, str]:
        """End the remaining tracks, then publish (completed) or keep `.partial` files."""
        outputs: dict[str, str] = {"tracking_report": str(self._paths.report)}
        if not self.started or self.closed:
            return outputs
        self.closed = True
        for summary in self.book.finish():
            self._summaries.write(dump_track_summary(summary))
        if completed:
            outputs["tracks"] = str(self._frames.finalize())
            outputs["track_summaries"] = str(self._summaries.finalize())
        else:
            self._frames.abort()
            self._summaries.abort()
            outputs["tracks_partial"] = str(self._paths.frames_partial)
            outputs["track_summaries_partial"] = str(self._paths.summaries_partial)
        if self.video is not None:
            published = self.video.close(completed=completed, end_ts_ms=end_ts_ms)
            if published is not None:
                outputs["annotated_video"] = str(published)
            elif self.video.frames_written:
                outputs["annotated_video_partial"] = str(self._paths.annotated_video_partial)
        return outputs


# --- Report --------------------------------------------------------------------------


def _parameters(
    stage: TrackingStage, config: TrackingConfig, sampling: SamplingConfig, include_predicted: bool
) -> TrackingParameters:
    return TrackingParameters(
        implementation=stage.tracker.implementation,
        high_threshold=config.high_threshold,
        low_threshold=config.low_threshold,
        new_track_threshold=config.new_track_threshold,
        match_threshold=config.match_threshold,
        fuse_score=config.fuse_score,
        lost_track_ms=config.lost_track_ms,
        include_predicted=include_predicted,
        sampling=SamplingSummary(
            target_fps=sampling.target_fps,
            start_ms=sampling.start_ms,
            end_ms=sampling.end_ms,
            max_frames=sampling.max_frames,
        ),
    )


def _stats_warnings(stats: TrackingStats, config: TrackingConfig) -> list[str]:
    warnings: list[str] = []
    if stats.gaps_longer_than_lost_track_ms:
        warnings.append(
            f"{stats.gaps_longer_than_lost_track_ms} gap(s) between processed frames exceed "
            f"lost_track_ms ({config.lost_track_ms} ms); every track ended across them"
        )
    if stats.detections_total and stats.detections_low == 0:
        warnings.append(
            "no detection fell between the low and high thresholds: low-confidence "
            "association never applied (were the detections filtered at a higher confidence?)"
        )
    return warnings


@dataclass(frozen=True, slots=True)
class _Outcome:
    status: RunStatus
    end_reason: str | None
    error: str | None
    started_at: datetime
    finished_at: datetime
    wall_time_s: float


def _build_report(
    *,
    run_id: str,
    camera_id: str,
    stage: TrackingStage,
    config: TrackingConfig,
    sampling: SamplingConfig,
    include_predicted: bool,
    source: TrackingSource,
    outcome: _Outcome,
    outputs: dict[str, str],
    warnings: list[str],
    detection_inference_ms_mean: float | None = None,
) -> TrackingReport:
    stats = stage.stats
    return TrackingReport(
        run_id=run_id,
        camera_id=camera_id,
        status=outcome.status,
        end_reason=outcome.end_reason,
        error=outcome.error,
        started_at_utc=outcome.started_at,
        finished_at_utc=outcome.finished_at,
        source=source,
        parameters=_parameters(stage, config, sampling, include_predicted),
        counts=counts_from(stats, active_at_end=stats.ended_at_run_end),
        durations=durations_from(stats),
        diagnostics=diagnostics_from(stats),
        performance=performance_from(
            stats,
            wall_time_s=outcome.wall_time_s,
            detection_inference_ms_mean=detection_inference_ms_mean,
        ),
        outputs=outputs,
        warnings=tuple([*warnings, *_stats_warnings(stats, config)]),
    )


# --- Replay ----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ReplayJob:
    """Track an observation JSONL; `sampling.target_fps=None` keeps every record."""

    run_id: str
    observations: Path
    tracking: TrackingConfig
    sampling: SamplingConfig
    output_dir: Path
    camera_id: str | None = None
    overwrite: bool = False
    include_predicted: bool = False
    annotate: bool = False
    video: Path | None = None
    timestamp_mode: TimestampMode = "auto"
    trail_ms: int = DEFAULT_TRAIL_MS

    def __post_init__(self) -> None:
        if self.annotate and self.video is None:
            raise ValueError("--annotate needs --video: the recording the observations came from")
        if self.video is not None and not self.annotate:
            raise ValueError("--video is only used to draw --annotate")


@dataclass(frozen=True, slots=True)
class DetectionProvenance:
    """What the detection report next to an observation file says (if present)."""

    report: str | None = None
    model_version: str | None = None
    confidence_threshold: float | None = None
    image_size: int | None = None
    device: str | None = None


def read_frame_records(path: Path) -> Iterator[FrameObservationRecord]:
    """Validated records of an observation JSONL, streamed in file order."""
    with path.open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            try:
                record = parse_frame_record(line)
            except ValidationError as exc:
                raise TrackingInputError(
                    f"{path.name}, line {line_number}: not an observation record "
                    f"({exc.error_count()} validation error(s))"
                ) from exc
            yield record


def checked_records(
    records: Iterator[FrameObservationRecord], camera_id: str
) -> Iterator[FrameObservationRecord]:
    """One camera, one detection run, strictly increasing frame indices and timestamps."""
    previous: FrameObservationRecord | None = None
    for record in records:
        if record.camera_id != camera_id:
            raise TrackingInputError(
                f"Frame {record.frame_index} belongs to camera {record.camera_id!r}, "
                f"not {camera_id!r}; each camera is tracked separately"
            )
        if previous is not None:
            if record.run_id != previous.run_id:
                raise TrackingInputError(
                    f"Frame {record.frame_index} belongs to run {record.run_id!r}, "
                    f"not {previous.run_id!r}; one file must hold one detection run"
                )
            if record.frame_index <= previous.frame_index or record.ts_ms <= previous.ts_ms:
                raise TrackingInputError(
                    f"Frame {record.frame_index} ({record.ts_ms} ms) does not follow frame "
                    f"{previous.frame_index} ({previous.ts_ms} ms); records must be in time order"
                )
        previous = record
        yield record


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(_HASH_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def detection_report_for(observations: Path) -> Path | None:
    """`<out>/observations/<run>/<cam>.jsonl` -> `<out>/reports/<run>/<cam>.json`, if it exists."""
    run_dir = observations.parent
    if run_dir.parent.name != "observations" or observations.suffix != ".jsonl":
        return None
    candidate = run_dir.parent.parent / "reports" / run_dir.name / f"{observations.stem}.json"
    return candidate if candidate.is_file() else None


def _str_or_none(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _float_or_none(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def _int_or_none(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def detection_provenance(observations: Path) -> tuple[DetectionProvenance, list[str]]:
    """Model and detection settings from the detection report, read leniently."""
    path = detection_report_for(observations)
    if path is None:
        return DetectionProvenance(), []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return DetectionProvenance(report=str(path)), [f"could not read {path}"]
    inference = data.get("inference") if isinstance(data, dict) else None
    if not isinstance(inference, dict):
        return DetectionProvenance(report=str(path)), []
    return (
        DetectionProvenance(
            report=str(path),
            model_version=_str_or_none(inference.get("model_version")),
            confidence_threshold=_float_or_none(inference.get("confidence_threshold")),
            image_size=_int_or_none(inference.get("image_size")),
            device=_str_or_none(inference.get("device")),
        ),
        [],
    )


def _first_record(path: Path) -> FrameObservationRecord | None:
    return next(read_frame_records(path), None)


def frame_for(frames: Iterator[VideoFrame], record: FrameObservationRecord) -> VideoFrame:
    """Advance the decoded frames to the record's frame and check that they match."""
    for frame in frames:
        if frame.frame_index < record.frame_index:
            continue
        if (
            frame.frame_index == record.frame_index
            and frame.ts_ms == record.ts_ms
            and (frame.width, frame.height) == (record.frame_width, record.frame_height)
        ):
            return frame
        raise TrackingInputError(
            f"Video frame {frame.frame_index} ({frame.ts_ms} ms, {frame.width}x{frame.height}) "
            f"does not match observation frame {record.frame_index} ({record.ts_ms} ms, "
            f"{record.frame_width}x{record.frame_height}); use the recording and --timestamps "
            "of the detection run"
        )
    raise TrackingInputError(
        f"The video ended before observation frame {record.frame_index}; "
        "the observations do not belong to this video"
    )


@dataclass
class _ReplayProgress:
    read: int = 0
    skipped: int = 0
    end_reason: str = "eof"
    cancelled: bool = False
    last_frame_ts_ms: int | None = None


def _replay_loop(
    stage: TrackingStage,
    records: Iterator[FrameObservationRecord],
    sampler: FrameSampler,
    frames: Iterator[VideoFrame] | None,
    cancel: threading.Event,
    progress: _ReplayProgress,
) -> None:
    for record in records:
        if cancel.is_set():
            progress.cancelled = True
            progress.end_reason = "cancelled"
            return
        progress.read += 1
        decision = sampler.decide(record.frame_index, record.ts_ms)
        if decision is SampleDecision.STOP:
            progress.end_reason = "sampling_limit"
            return
        if decision is SampleDecision.SKIP:
            progress.skipped += 1
            continue
        if frames is None:
            stage.process(record)
        else:
            frame = frame_for(frames, record)
            stage.add(frame, record)
            progress.last_frame_ts_ms = frame.ts_ms


def run_tracking_replay(
    job: ReplayJob,
    *,
    tracker_factory: TrackerFactory = bytetrack_factory,
    source: VideoSource | None = None,
    cancel: threading.Event | None = None,
    utc_now: Callable[[], datetime] = lambda: datetime.now(UTC),
    cv2_module: Any = None,
    clock: Callable[[], float] = time.perf_counter,
) -> TrackingReport:
    """Track an observation file (no model) and write tracks, summaries and a report.

    On failure the report (status `failed`) is written, the `.partial`
    outputs are kept and the error is re-raised.
    """
    observations = job.observations
    if not observations.is_file():
        raise TrackingInputError(f"Observation file not found: {observations}")
    first = _first_record(observations)
    if first is not None and job.camera_id is not None and first.camera_id != job.camera_id:
        raise TrackingInputError(
            f"{observations.name} holds camera {first.camera_id!r}, not {job.camera_id!r}"
        )
    camera_id = job.camera_id or (first.camera_id if first is not None else None)
    if camera_id is None:
        raise TrackingInputError(
            f"{observations.name} has no frame records; pass --camera-id to record an empty run"
        )
    paths = TrackingPaths(job.output_dir, job.run_id, camera_id)
    if not job.overwrite:
        paths.refuse_existing()
    provenance, warnings = detection_provenance(observations)
    threshold = provenance.confidence_threshold
    if threshold is not None and threshold > job.tracking.low_threshold:
        warnings.append(
            f"the detections were filtered at confidence {threshold:g}, above the low "
            f"association threshold {job.tracking.low_threshold:g}"
        )
    digest = file_sha256(observations)
    cancel = cancel or threading.Event()
    stage = TrackingStage(
        run_id=job.run_id,
        camera_id=camera_id,
        tracker=tracker_factory(job.tracking, camera_id),
        config=job.tracking,
        paths=paths,
        overwrite=job.overwrite,
        include_predicted=job.include_predicted,
        annotate=job.annotate,
        trail_ms=job.trail_ms,
        sampling=job.sampling,
        cv2_module=cv2_module,
        clock=clock,
    )
    sampler = FrameSampler(job.sampling)
    progress = _ReplayProgress()
    video_label: str | None = None
    started_at = utc_now()
    started = clock()

    def report_for(status: RunStatus, error: str | None, completed: bool) -> TrackingReport:
        end_ts = progress.last_frame_ts_ms
        outputs = stage.close(completed=completed, end_ts_ms=end_ts)
        outcome = _Outcome(
            status=status,
            end_reason=None if status == "failed" else progress.end_reason,
            error=error,
            started_at=started_at,
            finished_at=utc_now(),
            wall_time_s=max(0.0, clock() - started),
        )
        report = _build_report(
            run_id=job.run_id,
            camera_id=camera_id,
            stage=stage,
            config=job.tracking,
            sampling=job.sampling,
            include_predicted=job.include_predicted,
            source=TrackingSource(
                mode="replay",
                camera_id=camera_id,
                source_run_id=None if first is None else first.run_id,
                observations_file=str(observations),
                observations_sha256=digest,
                detection_report=provenance.report,
                video=video_label,
                model_version=provenance.model_version,
                detection_confidence_threshold=provenance.confidence_threshold,
                detection_image_size=provenance.image_size,
                detection_image_size_source=None,
                detection_device=provenance.device,
                records_read=progress.read,
                records_skipped=progress.skipped,
                min_detection_confidence=stage.stats.min_detection_confidence,
            ),
            outcome=outcome,
            outputs=outputs,
            warnings=warnings,
        )
        write_tracking_report(report, paths.report)
        return report

    video = source
    if video is None and job.video is not None:
        video = RecordedVideoSource(
            job.video, run_id=job.run_id, camera_id=camera_id, timestamp_mode=job.timestamp_mode
        )
    records = checked_records(read_frame_records(observations), camera_id)
    try:
        if video is None:
            stage.start(None)
            _replay_loop(stage, records, sampler, None, cancel, progress)
        else:
            with video:
                metadata = video.open()
                video_label = metadata.source_label
                stage.start(metadata)
                _replay_loop(stage, records, sampler, video.frames(), cancel, progress)
    except KeyboardInterrupt:
        progress.cancelled = True
        progress.end_reason = "cancelled"
    except BaseException as exc:
        if stage.started:
            report_for("failed", f"{type(exc).__name__}: {exc}", completed=False)
        raise
    if progress.cancelled:
        return report_for("cancelled", None, completed=False)
    return report_for("completed", None, completed=True)


# --- Direct video ------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class VideoTrackingJob:
    """Detect and track in one pass; `detection.annotate` must stay False."""

    detection: DetectionJob
    tracking: TrackingConfig
    include_predicted: bool = False
    annotate: bool = False
    trail_ms: int = DEFAULT_TRAIL_MS
    image_size_source: ImageSizeSource = "explicit"

    def __post_init__(self) -> None:
        if self.detection.annotate:
            raise ValueError("the tracking run draws its own video; annotate the tracking job")
        confidence = self.detection.detector.confidence
        if confidence > self.tracking.low_threshold:
            raise ValueError(
                f"detection confidence {confidence:g} is above the low association threshold "
                f"{self.tracking.low_threshold:g}: detections in between would never reach the "
                "tracker; lower --conf or raise --track-low-thresh"
            )


def _video_source(
    job: VideoTrackingJob, stage: TrackingStage, detection_report: RunReport | None
) -> TrackingSource:
    detection = job.detection
    inference = None if detection_report is None else detection_report.inference
    outputs: dict[str, str] = {} if detection_report is None else detection_report.outputs
    processing = None if detection_report is None else detection_report.processing
    return TrackingSource(
        mode="video",
        camera_id=detection.camera_id,
        source_run_id=detection.run_id,
        observations_file=outputs.get("observations") or outputs.get("observations_partial"),
        observations_sha256=None,
        detection_report=outputs.get("report"),
        video=None if detection_report is None else detection_report.source.source_label,
        model_version=None if inference is None else inference.model_version,
        detection_confidence_threshold=detection.detector.confidence,
        detection_image_size=detection.detector.image_size,
        detection_image_size_source=job.image_size_source,
        detection_device=None if inference is None else inference.device,
        records_read=stage.stats.frames_processed,
        records_skipped=0 if processing is None else processing.frames_skipped,
        min_detection_confidence=stage.stats.min_detection_confidence,
    )


def run_tracking_video(
    job: VideoTrackingJob,
    *,
    tracker_factory: TrackerFactory = bytetrack_factory,
    detector: Detector[Any] | None = None,
    source: VideoSource | None = None,
    cancel: threading.Event | None = None,
    utc_now: Callable[[], datetime] = lambda: datetime.now(UTC),
    cv2_module: Any = None,
    clock: Callable[[], float] = time.perf_counter,
) -> TrackingReport:
    """Detect people in a video, track them and export detections and tracks.

    Existing tracking or detection outputs are refused before anything is
    opened (unless overwriting). On failure after processing started, both
    reports are written with status `failed` and the error is re-raised.
    """
    detection = job.detection
    paths = TrackingPaths(detection.output_dir, detection.run_id, detection.camera_id)
    if not detection.overwrite:
        paths.refuse_existing()
    stage = TrackingStage(
        run_id=detection.run_id,
        camera_id=detection.camera_id,
        tracker=tracker_factory(job.tracking, detection.camera_id),
        config=job.tracking,
        paths=paths,
        overwrite=detection.overwrite,
        include_predicted=job.include_predicted,
        annotate=job.annotate,
        trail_ms=job.trail_ms,
        sampling=detection.sampling,
        cv2_module=cv2_module,
        clock=clock,
    )
    started_at = utc_now()
    started = clock()

    def report_for(
        detection_report: RunReport | None,
        status: RunStatus,
        end_reason: str | None,
        error: str | None,
        end_ts_ms: int | None,
    ) -> TrackingReport:
        outputs = stage.close(completed=status == "completed", end_ts_ms=end_ts_ms)
        wall_time = max(0.0, clock() - started)
        inference_ms_mean: float | None = None
        warnings: list[str] = []
        if detection_report is not None:
            outputs.update(detection_report.outputs)
            wall_time = detection_report.processing.wall_time_s
            inference_ms_mean = detection_report.processing.inference_ms_mean
            warnings = list(detection_report.warnings)
        report = _build_report(
            run_id=detection.run_id,
            camera_id=detection.camera_id,
            stage=stage,
            config=job.tracking,
            sampling=detection.sampling,
            include_predicted=job.include_predicted,
            source=_video_source(job, stage, detection_report),
            outcome=_Outcome(
                status=status,
                end_reason=end_reason,
                error=error,
                started_at=started_at,
                finished_at=utc_now(),
                wall_time_s=wall_time,
            ),
            outputs=outputs,
            warnings=warnings,
            detection_inference_ms_mean=inference_ms_mean,
        )
        write_tracking_report(report, paths.report)
        return report

    try:
        detection_report = run_detection(
            detection,
            detector=detector,
            source=source,
            cancel=cancel,
            utc_now=utc_now,
            cv2_module=cv2_module,
            frame_consumer=stage,
        )
    except BaseException as exc:
        if stage.started:
            report_for(None, "failed", None, f"{type(exc).__name__}: {exc}", None)
        raise
    _logger.info(
        "Tracking finished: %d frames, %d track IDs (%d confirmed)",
        stage.stats.frames_processed,
        stage.stats.tracks_created,
        stage.stats.tracks_confirmed,
    )
    return report_for(
        detection_report,
        detection_report.status,
        detection_report.end_reason,
        detection_report.error,
        detection_report.timeline.last_decoded_ts_ms,
    )
