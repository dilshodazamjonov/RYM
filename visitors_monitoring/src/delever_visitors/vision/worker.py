"""Inference worker: command line and run orchestration.

    python -m delever_visitors.vision inspect  --video PATH --camera-id CAM
    python -m delever_visitors.vision validate --video PATH --camera-id CAM [--target-fps 10]
    python -m delever_visitors.vision detect   --video PATH --camera-id CAM --run-id RUN
                                               --weights models/visitors/<file>.pt
    python -m delever_visitors.vision frames   --video PATH --camera-id CAM --run-id RUN
                                               --at 0 30 60 [--grid] [--contact-sheet]

`inspect`, `validate` and `frames` need neither model weights nor a GPU.
`detect` writes `outputs/observations/<run>/<camera>.jsonl` and
`outputs/reports/<run>/<camera>.json`; `frames` writes calibration stills to
`outputs/calibration/<camera>/<run>/` (see `vision.calibration`).
Live sources: `--webcam INDEX` or `--rtsp-env VAR` (the RTSP URL is read from
an environment variable so credentials stay out of the command line).
Nothing here connects to PostgreSQL. Results are printed as JSON on stdout;
logs go to stderr.

Exit codes: 0 success, 1 processing failure, 2 invalid arguments or settings,
3 missing/unreadable input (video, weights, libraries), 4 output exists,
5 inference device unavailable, 6 `frames`: some requested times are beyond
the end of the recording (the others were extracted), 130 cancelled.
"""

import argparse
import json
import os
import signal
import sys
import threading
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from fractions import Fraction
from pathlib import Path
from types import TracebackType
from typing import Any, Final, Protocol, Self

from pydantic import ValidationError

from delever_visitors.core.errors import (
    DeleverVisitorsError,
    DetectionError,
    InferenceDeviceError,
    LiveSourceUnavailableError,
    ModelWeightsError,
    OptionalDependencyError,
    OutputExistsError,
    ProjectRootNotFoundError,
    TimestampError,
    VideoDecodeError,
    VideoOpenError,
    VideoSourceNotFoundError,
)
from delever_visitors.core.logging_config import configure_logging, get_logger
from delever_visitors.core.settings import Settings, default_env_file, load_settings
from delever_visitors.domain.observations import Detector
from delever_visitors.vision.calibration import (
    DEFAULT_GRID_DIVISIONS,
    CalibrationPaths,
    OpenCVImageTools,
    extract_calibration_frames,
    grid_lines,
    parse_requested_times,
)
from delever_visitors.vision.detection.yolo import DetectorConfig, YoloPersonDetector
from delever_visitors.vision.export.annotated import AnnotatedVideoWriter
from delever_visitors.vision.export.observations import ObservationJsonlWriter, OutputPaths
from delever_visitors.vision.export.report import (
    InferenceSummary,
    ProcessingSummary,
    RunReport,
    RunStatus,
    SamplingSummary,
    SourceTimelineSummary,
    TimingSummary,
    write_report,
)
from delever_visitors.vision.frames import (
    MetadataCheck,
    SourceMetadata,
    SourceType,
    VideoFrame,
    check_metadata,
)
from delever_visitors.vision.pipeline import PipelineStats, ProcessingPipeline
from delever_visitors.vision.sampling import FrameSampler, SampleDecision, SamplingConfig
from delever_visitors.vision.sources.capture import CaptureFactory, open_opencv_capture
from delever_visitors.vision.sources.live import LiveVideoSource
from delever_visitors.vision.sources.recorded import RecordedVideoSource
from delever_visitors.vision.timestamps import TimestampMode, TimingStats

EXIT_OK: Final = 0
EXIT_FAILURE: Final = 1
EXIT_USAGE: Final = 2
EXIT_INPUT: Final = 3
EXIT_OUTPUT_EXISTS: Final = 4
EXIT_DEVICE: Final = 5
EXIT_PARTIAL: Final = 6
EXIT_CANCELLED: Final = 130

_FALLBACK_ANNOTATION_FPS: Final = Fraction(10)

_logger = get_logger(__name__)


class VideoSource(Protocol):
    """What the worker needs from a source (recorded, live or a test fake)."""

    @property
    def warnings(self) -> list[str]: ...

    @property
    def end_reason(self) -> str | None: ...

    @property
    def timing_stats(self) -> TimingStats | None: ...

    @property
    def is_live(self) -> bool: ...

    def open(self) -> SourceMetadata: ...

    def probe(self) -> VideoFrame: ...

    def frames(self) -> Iterator[VideoFrame]: ...

    def close(self) -> None: ...

    def __enter__(self) -> Self: ...

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None: ...


# --- Sources ----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SourceSpec:
    """What to open: a file path, a webcam index or an RTSP URL."""

    kind: SourceType
    target: str | int


def open_source(
    spec: SourceSpec,
    *,
    run_id: str,
    camera_id: str,
    timestamp_mode: TimestampMode = "auto",
    stop_event: threading.Event | None = None,
    capture_factory: CaptureFactory = open_opencv_capture,
) -> VideoSource:
    """Create (not yet open) the source for `spec`."""
    if spec.kind == "file":
        return RecordedVideoSource(
            Path(str(spec.target)),
            run_id=run_id,
            camera_id=camera_id,
            timestamp_mode=timestamp_mode,
            capture_factory=capture_factory,
        )
    return LiveVideoSource(
        spec.target,
        run_id=run_id,
        camera_id=camera_id,
        capture_factory=capture_factory,
        stop_event=stop_event,
    )


# --- inspect / validate -------------------------------------------------------------------


def inspect_source(source: VideoSource) -> dict[str, Any]:
    """Metadata plus a decode check of the first frame (no model, no GPU)."""
    with source:
        metadata = source.open()
        first = source.probe()
        return {
            "metadata": metadata.model_dump(mode="json"),
            "first_frame": {"width": first.width, "height": first.height},
            "decodable": True,
            "warnings": list(source.warnings),
        }


class _TimelineProbe:
    """Collects selected timestamps and gaps while validating (bounded memory)."""

    def __init__(self, keep: int) -> None:
        self._keep = keep
        self.samples: list[dict[str, Any]] = []
        self._previous_ts: int | None = None
        self.min_gap_ms: int | None = None
        self.max_gap_ms: int | None = None

    def __call__(self, frame: VideoFrame, decision: SampleDecision) -> None:
        if decision is not SampleDecision.PROCESS:
            return
        if len(self.samples) < self._keep:
            self.samples.append(
                {
                    "frame_index": frame.frame_index,
                    "ts_ms": frame.ts_ms,
                    "ts_source": frame.ts_source,
                }
            )
        if self._previous_ts is not None:
            gap = frame.ts_ms - self._previous_ts
            self.min_gap_ms = gap if self.min_gap_ms is None else min(self.min_gap_ms, gap)
            self.max_gap_ms = gap if self.max_gap_ms is None else max(self.max_gap_ms, gap)
        self._previous_ts = frame.ts_ms


def validate_source(
    source: VideoSource,
    sampling: SamplingConfig,
    *,
    run_id: str,
    cancel: threading.Event | None = None,
    keep_samples: int = 20,
) -> dict[str, Any]:
    """Decode, timestamp and sample without inference; report what would be processed.

    `metadata` holds what the container *reports*; `metadata_check` compares it
    with what was decoded. Every count and time here was measured during this
    call; nothing is estimated.
    """
    probe = _TimelineProbe(keep_samples)
    with source:
        metadata = source.open()
        sampler = FrameSampler(sampling)
        pipeline = ProcessingPipeline(
            run_id=run_id, source=source, sampler=sampler, cancel=cancel, on_frame=probe
        )
        stats = pipeline.run()
        end_reason = _end_reason(source, stats)
        return {
            "status": stats.status,
            "end_reason": end_reason,
            "camera_id": metadata.camera_id,
            "metadata": metadata.model_dump(mode="json"),
            "metadata_check": _metadata_check(metadata, source, stats).model_dump(mode="json"),
            "timing": _timing_summary(source.timing_stats),
            "frames_decoded": stats.frames_decoded,
            "first_decoded_ts_ms": stats.first_decoded_ts_ms,
            "last_decoded_ts_ms": stats.last_decoded_ts_ms,
            "decoded_span_ms": stats.source_covered_ms,
            "ended_early": end_reason == "ended_early",
            "sampling": _sampling_summary(sampling).model_dump(mode="json"),
            "frames_selected": stats.frames_processed,
            "frames_skipped": stats.frames_skipped,
            "duplicate_frames_skipped": sampler.duplicates,
            "selected_gap_ms": {"min": probe.min_gap_ms, "max": probe.max_gap_ms},
            "first_selected_frames": probe.samples,
            "wall_time_s": round(stats.wall_time_s, 3),
            "decode_fps": _round_or_none(stats.decode_fps),
            "warnings": list(source.warnings),
        }


# --- detect -------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class DetectionJob:
    run_id: str
    camera_id: str
    source: SourceSpec
    sampling: SamplingConfig
    detector: DetectorConfig
    output_dir: Path
    overwrite: bool = False
    annotate: bool = False
    timestamp_mode: TimestampMode = "auto"


def run_detection(
    job: DetectionJob,
    *,
    detector: Detector[Any] | None = None,
    source: VideoSource | None = None,
    cancel: threading.Event | None = None,
    utc_now: Callable[[], datetime] = lambda: datetime.now(UTC),
    cv2_module: Any = None,
) -> RunReport:
    """Run person detection over one source and export observations and a report.

    Order: refuse existing outputs (unless overwriting), open and check the
    source, load the model, then process. `detector` and `source` default to
    the YOLO adapter and the source described by `job`; tests inject fakes.
    On failure the report (status `failed`) is written, the `.partial`
    observations are kept and the error is re-raised.
    """
    paths = OutputPaths.for_run(job.output_dir, job.run_id, job.camera_id)
    if not job.overwrite and paths.existing():
        paths.prepare(overwrite=False)  # raises OutputExistsError naming the files
    cancel = cancel or threading.Event()
    video = source or open_source(
        job.source,
        run_id=job.run_id,
        camera_id=job.camera_id,
        timestamp_mode=job.timestamp_mode,
        stop_event=cancel,
    )
    with video:
        metadata = video.open()
        active: Detector[Any] = detector or YoloPersonDetector.load(job.detector)
        paths.prepare(overwrite=job.overwrite)
        started_at = utc_now()
        sampler = FrameSampler(job.sampling)
        annotator = (
            AnnotatedVideoWriter(
                paths.annotated_video,
                paths.annotated_video_partial,
                output_fps=_annotation_fps(metadata, job.sampling),
                cv2_module=cv2_module,
            )
            if job.annotate
            else None
        )
        with ObservationJsonlWriter(paths) as writer:
            pipeline = ProcessingPipeline(
                run_id=job.run_id,
                source=video,
                sampler=sampler,
                detector=active,
                sink=writer,
                annotator=annotator,
                cancel=cancel,
            )

            def finish(error: BaseException | None) -> RunReport:
                stats = pipeline.stats
                # A user stop is the normal end of a live run; for a recording it is a cancel.
                completed = error is None and (
                    stats.status == "completed" or (stats.status == "cancelled" and video.is_live)
                )
                outputs: dict[str, str] = {"report": str(paths.report)}
                if completed:
                    outputs["observations"] = str(writer.finalize())
                else:
                    writer.abort()
                    outputs["observations_partial"] = str(paths.observations_partial)
                if annotator is not None:
                    published = annotator.close(
                        completed=completed, end_ts_ms=stats.last_decoded_ts_ms
                    )
                    if published is not None:
                        outputs["annotated_video"] = str(published)
                    elif annotator.frames_written:
                        outputs["annotated_video_partial"] = str(paths.annotated_video_partial)
                status: RunStatus = "completed" if completed else "cancelled"
                if error is not None:
                    status = "failed"
                live_stop = completed and stats.status == "cancelled"
                report = _build_report(
                    job=job,
                    source=video,
                    metadata=metadata,
                    sampler=sampler,
                    stats=stats,
                    detector=active,
                    status=status,
                    end_reason="stopped_by_user" if live_stop else _end_reason(video, stats),
                    error=None if error is None else f"{type(error).__name__}: {error}",
                    started_at=started_at,
                    finished_at=utc_now(),
                    outputs=outputs,
                )
                write_report(report, paths.report)
                return report

            try:
                pipeline.run()
            except BaseException as exc:
                finish(exc)
                raise
            return finish(None)


# --- Report helpers ---------------------------------------------------------------------------


def _annotation_fps(metadata: SourceMetadata, sampling: SamplingConfig) -> Fraction:
    if metadata.nominal_fps is not None and metadata.nominal_fps > 0:
        return Fraction(metadata.nominal_fps).limit_denominator(1001)
    if sampling.target_fps is not None:
        return Fraction(sampling.target_fps).limit_denominator(1001)
    return _FALLBACK_ANNOTATION_FPS


def _end_reason(source: VideoSource, stats: PipelineStats) -> str | None:
    if stats.stopped_by_sampler:
        return "sampling_limit"
    if stats.status == "cancelled":
        return "cancelled"
    return source.end_reason


def _metadata_check(
    metadata: SourceMetadata, source: VideoSource, stats: PipelineStats
) -> MetadataCheck:
    """Reported container metadata versus the frames this run actually decoded."""
    reached_end = (
        not stats.stopped_by_sampler
        and stats.status == "completed"
        and source.end_reason in ("eof", "ended_early")
    )
    return check_metadata(
        metadata,
        frames_decoded=stats.frames_decoded,
        first_ts_ms=stats.first_decoded_ts_ms,
        last_ts_ms=stats.last_decoded_ts_ms,
        reached_end=reached_end,
    )


def _sampling_summary(sampling: SamplingConfig) -> SamplingSummary:
    return SamplingSummary(
        target_fps=sampling.target_fps,
        start_ms=sampling.start_ms,
        end_ms=sampling.end_ms,
        max_frames=sampling.max_frames,
    )


def _timing_summary(timing: TimingStats | None) -> dict[str, Any] | None:
    return None if timing is None else _timing_model(timing).model_dump(mode="json")


def _timing_model(timing: TimingStats) -> TimingSummary:
    return TimingSummary(
        mode=timing.mode,
        quality=timing.quality,
        frames=timing.frames,
        from_pts=timing.from_pts,
        from_frame_index=timing.from_frame_index,
        from_monotonic_clock=timing.from_monotonic_clock,
        fallbacks=timing.fallbacks,
        missing_pts=timing.missing_pts,
        non_increasing_pts=timing.non_increasing_pts,
        adjusted_for_monotonicity=timing.adjusted_for_monotonicity,
    )


def _inference_summary(job: DetectionJob, detector: Detector[Any]) -> InferenceSummary:
    config = job.detector
    return InferenceSummary(
        weights_file=config.weights.name,
        model_version=detector.model_version,
        requested_device=config.device,
        device=str(getattr(detector, "device", config.device)),
        half_precision=bool(getattr(detector, "half", config.half)),
        confidence_threshold=config.confidence,
        iou_threshold=config.iou,
        image_size=config.image_size,
        person_class_ids=tuple(getattr(detector, "person_class_ids", ())),
    )


def _round_or_none(value: float | None) -> float | None:
    return None if value is None else round(value, 3)


def _build_report(
    *,
    job: DetectionJob,
    source: VideoSource,
    metadata: SourceMetadata,
    sampler: FrameSampler,
    stats: PipelineStats,
    detector: Detector[Any],
    status: RunStatus,
    end_reason: str | None,
    error: str | None,
    started_at: datetime,
    finished_at: datetime,
    outputs: dict[str, str],
) -> RunReport:
    timing = source.timing_stats
    first, last = stats.first_processed_ts_ms, stats.last_processed_ts_ms
    return RunReport(
        run_id=job.run_id,
        camera_id=job.camera_id,
        status=status,
        end_reason=end_reason,
        error=error,
        started_at_utc=started_at,
        finished_at_utc=finished_at,
        source=metadata,
        metadata_check=_metadata_check(metadata, source, stats),
        sampling=_sampling_summary(job.sampling),
        inference=_inference_summary(job, detector),
        timing=None if timing is None else _timing_model(timing),
        timeline=SourceTimelineSummary(
            first_decoded_ts_ms=stats.first_decoded_ts_ms,
            last_decoded_ts_ms=stats.last_decoded_ts_ms,
            first_processed_ts_ms=first,
            last_processed_ts_ms=last,
            covered_ms=None if first is None or last is None else last - first,
        ),
        processing=ProcessingSummary(
            frames_decoded=stats.frames_decoded,
            frames_processed=stats.frames_processed,
            frames_skipped=stats.frames_skipped,
            duplicate_frames_skipped=sampler.duplicates,
            live_frames_dropped=int(getattr(source, "dropped_frames", 0)),
            live_reconnects=int(getattr(source, "reconnects", 0)),
            raw_person_detections=stats.detections,
            frames_with_detections=stats.frames_with_detections,
            frames_without_detections=stats.frames_without_detections,
            mean_detections_per_processed_frame=_round_or_none(stats.mean_detections_per_frame),
            max_detections_in_one_frame=stats.max_detections_per_frame,
            rejected_detections=int(getattr(detector, "rejected_detections", 0)),
            wall_time_s=round(stats.wall_time_s, 3),
            decode_fps=_round_or_none(stats.decode_fps),
            effective_processing_fps=_round_or_none(stats.effective_processing_fps),
            inference_calls=stats.inference_calls,
            inference_ms_total=round(stats.inference_ms_total, 3),
            inference_ms_mean=_round_or_none(stats.inference_ms_mean),
            inference_ms_min=_round_or_none(stats.inference_ms_min),
            inference_ms_max=_round_or_none(stats.inference_ms_max),
        ),
        outputs=outputs,
        warnings=tuple(source.warnings),
    )


# --- Command line -----------------------------------------------------------------------------


def _add_source_arguments(parser: argparse.ArgumentParser) -> None:
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--video", type=Path, help="recorded video file")
    group.add_argument("--webcam", type=int, metavar="INDEX", help="local camera index")
    group.add_argument(
        "--rtsp-env",
        metavar="VAR",
        help="name of an environment variable holding the RTSP URL "
        "(keeps credentials out of the command line and logs)",
    )
    parser.add_argument("--camera-id", required=True, help="camera identifier, e.g. door")
    parser.add_argument(
        "--timestamps",
        choices=("auto", "frame_index"),
        default="auto",
        help="recorded files: decoder timestamps with fallback (auto) or index/FPS only",
    )


def _add_sampling_arguments(parser: argparse.ArgumentParser, settings: Settings) -> None:
    rate = parser.add_mutually_exclusive_group()
    rate.add_argument(
        "--target-fps",
        type=float,
        default=settings.inference_target_fps,
        help="frames per second of video time to process (default %(default)s)",
    )
    rate.add_argument("--every-frame", action="store_true", help="process every decoded frame")
    parser.add_argument("--start-ms", type=int, help="first video time to process (inclusive)")
    parser.add_argument("--end-ms", type=int, help="video time to stop at (exclusive)")
    parser.add_argument("--max-frames", type=int, help="stop after this many processed frames")


def build_parser(settings: Settings) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m delever_visitors.vision",
        description="Delever Vision video processing and person-detection worker.",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    inspect = commands.add_parser("inspect", help="show source metadata (no model)")
    _add_source_arguments(inspect)

    validate = commands.add_parser(
        "validate", help="decode, timestamp and sample without inference (no model)"
    )
    _add_source_arguments(validate)
    _add_sampling_arguments(validate, settings)
    validate.add_argument("--run-id", default="validation")
    validate.add_argument("--show", type=int, default=20, help="selected frames to list")

    detect = commands.add_parser("detect", help="run person detection and export results")
    _add_source_arguments(detect)
    _add_sampling_arguments(detect, settings)
    detect.add_argument("--run-id", required=True, help="analysis run identifier, e.g. demo1")
    detect.add_argument(
        "--weights",
        type=Path,
        default=settings.person_model_path,
        help="local .pt weights (default: DELEVER_VISITORS_PERSON_MODEL_PATH)",
    )
    detect.add_argument("--device", default=settings.inference_device, help="auto|cpu|cuda|cuda:N")
    detect.add_argument("--conf", type=float, default=settings.person_detection_confidence)
    detect.add_argument("--iou", type=float, default=settings.person_detection_iou)
    detect.add_argument("--imgsz", type=int, default=settings.inference_image_size)
    detect.add_argument(
        "--half",
        action=argparse.BooleanOptionalAction,
        default=settings.inference_half_precision,
        help="FP16 inference (CUDA only)",
    )
    detect.add_argument("--output-dir", type=Path, default=settings.output_dir)
    detect.add_argument("--overwrite", action="store_true", help="replace existing outputs")
    detect.add_argument(
        "--annotate", action="store_true", help="also write an annotated MP4 (debugging)"
    )

    frames = commands.add_parser(
        "frames", help="extract original-resolution PNG stills for camera calibration (no model)"
    )
    frames.add_argument("--video", type=Path, required=True, help="recorded video file")
    frames.add_argument("--camera-id", required=True, help="camera identifier, e.g. G421")
    frames.add_argument(
        "--run-id", required=True, help="names the output folder, e.g. g421_cal_20180307_1650"
    )
    frames.add_argument(
        "--at",
        type=float,
        nargs="+",
        required=True,
        metavar="SECONDS",
        help="video times in seconds; the nearest decoded frame is saved for each",
    )
    frames.add_argument(
        "--timestamps",
        choices=("auto", "frame_index"),
        default="auto",
        help="decoder timestamps with fallback (auto) or index/FPS only",
    )
    frames.add_argument(
        "--output-dir",
        type=Path,
        default=settings.output_dir / "calibration",
        help="parent folder; files go to <output-dir>/<camera-id>/<run-id>/",
    )
    frames.add_argument(
        "--grid", action="store_true", help="also write copies with a labelled coordinate grid"
    )
    frames.add_argument(
        "--grid-divisions",
        type=int,
        default=DEFAULT_GRID_DIVISIONS,
        help="grid lines per axis (default %(default)s, i.e. every 0.1)",
    )
    frames.add_argument(
        "--contact-sheet", action="store_true", help="also write one labelled overview image"
    )
    frames.add_argument("--overwrite", action="store_true", help="replace this run's stills")
    return parser


def _run_frames(args: argparse.Namespace) -> tuple[int, dict[str, Any]]:
    """`frames` command: decode up to the last requested time and save stills."""
    requested = parse_requested_times(list(args.at))
    grid_divisions: int | None = int(args.grid_divisions) if args.grid else None
    if grid_divisions is not None:
        grid_lines(1, 1, grid_divisions)  # validates the range before decoding
    mode: TimestampMode = "frame_index" if args.timestamps == "frame_index" else "auto"
    video = Path(args.video).expanduser().resolve()
    paths = CalibrationPaths.for_run(Path(args.output_dir), args.camera_id, args.run_id)
    source = RecordedVideoSource(
        video, run_id=args.run_id, camera_id=args.camera_id, timestamp_mode=mode
    )
    with source:
        metadata = source.open()
        paths.prepare(overwrite=bool(args.overwrite))
        manifest = extract_calibration_frames(
            source.frames(),
            camera_id=args.camera_id,
            run_id=args.run_id,
            video_file=video.name,
            metadata=metadata,
            requested_ms=requested,
            paths=paths,
            tools=OpenCVImageTools(),
            timestamp_mode=mode,
            grid_divisions=grid_divisions,
            contact_sheet=bool(args.contact_sheet),
            warnings=lambda: source.warnings,
        )
    out_of_range = [frame.requested_s for frame in manifest.out_of_range]
    result = {
        "output_dir": str(paths.root),
        "manifest": str(paths.manifest),
        "contact_sheet": manifest.contact_sheet,
        "frames_decoded": manifest.frames_decoded,
        "last_decoded_ts_ms": manifest.last_decoded_ts_ms,
        "extracted": [
            {
                "requested_s": frame.requested_s,
                "actual_ts_ms": frame.actual_ts_ms,
                "frame_index": frame.frame_index,
                "size": f"{frame.width}x{frame.height}",
                "clean_file": frame.clean_file,
                "grid_file": frame.grid_file,
            }
            for frame in manifest.frames
            if frame.status == "extracted"
        ],
        "out_of_range_s": out_of_range,
        "warnings": list(manifest.warnings),
    }
    if out_of_range:
        _logger.warning(
            "Requested time(s) beyond the end of the recording: %s",
            ", ".join(f"{value:g}s" for value in out_of_range),
        )
    return (EXIT_PARTIAL if out_of_range else EXIT_OK), result


def source_spec_from_args(args: argparse.Namespace) -> SourceSpec:
    if args.video is not None:
        return SourceSpec("file", str(Path(args.video).expanduser().resolve()))
    if args.webcam is not None:
        if args.webcam < 0:
            raise ValueError("--webcam must be a non-negative camera index")
        return SourceSpec("webcam", int(args.webcam))
    url = os.environ.get(str(args.rtsp_env), "").strip()
    if not url:
        raise ValueError(f"environment variable {args.rtsp_env} is not set or empty")
    if not url.lower().startswith(("rtsp://", "rtsps://")):
        raise ValueError(f"environment variable {args.rtsp_env} does not hold an rtsp:// URL")
    return SourceSpec("rtsp", url)


def _sampling_config(args: argparse.Namespace) -> SamplingConfig:
    return SamplingConfig(
        target_fps=None if args.every_frame else float(args.target_fps),
        start_ms=args.start_ms,
        end_ms=args.end_ms,
        max_frames=args.max_frames,
    )


def _run_command(args: argparse.Namespace, cancel: threading.Event) -> tuple[int, dict[str, Any]]:
    if args.command == "frames":
        return _run_frames(args)
    spec = source_spec_from_args(args)
    mode: TimestampMode = "frame_index" if args.timestamps == "frame_index" else "auto"
    if args.command == "inspect":
        source = open_source(spec, run_id="inspect", camera_id=args.camera_id, stop_event=cancel)
        return EXIT_OK, inspect_source(source)

    sampling = _sampling_config(args)
    unbounded_live = spec.kind != "file" and sampling.max_frames is None and sampling.end_ms is None
    if args.command == "validate":
        if unbounded_live:
            raise ValueError("validating a live source needs --max-frames or --end-ms")
        source = open_source(
            spec,
            run_id=args.run_id,
            camera_id=args.camera_id,
            timestamp_mode=mode,
            stop_event=cancel,
        )
        result = validate_source(
            source, sampling, run_id=args.run_id, cancel=cancel, keep_samples=max(0, args.show)
        )
        return (EXIT_CANCELLED if result["status"] == "cancelled" else EXIT_OK), result

    if args.weights is None:
        raise ModelWeightsError(
            "No weights given: pass --weights models/visitors/<file>.pt "
            "or set DELEVER_VISITORS_PERSON_MODEL_PATH"
        )
    if unbounded_live:
        _logger.info("Live detection runs until Ctrl+C (or set --max-frames / --end-ms)")
    job = DetectionJob(
        run_id=args.run_id,
        camera_id=args.camera_id,
        source=spec,
        sampling=sampling,
        detector=DetectorConfig(
            weights=Path(args.weights),
            device=args.device,
            confidence=args.conf,
            iou=args.iou,
            image_size=args.imgsz,
            half=bool(args.half),
        ),
        output_dir=Path(args.output_dir),
        overwrite=bool(args.overwrite),
        annotate=bool(args.annotate),
        timestamp_mode=mode,
    )
    report = run_detection(job, cancel=cancel)
    processing = report.processing
    summary = {
        "status": report.status,
        "end_reason": report.end_reason,
        "device": None if report.inference is None else report.inference.device,
        "timing_quality": None if report.timing is None else report.timing.quality,
        "metadata_check": report.metadata_check.frame_count_status,
        "video_ms_processed": report.timeline.covered_ms,
        "frames_processed": processing.frames_processed,
        "raw_person_detections": processing.raw_person_detections,
        "frames_without_detections": processing.frames_without_detections,
        "mean_detections_per_processed_frame": processing.mean_detections_per_processed_frame,
        "inference_ms_mean": processing.inference_ms_mean,
        "effective_processing_fps": processing.effective_processing_fps,
        "wall_time_s": processing.wall_time_s,
        "note": "raw detections are per-frame boxes, not unique visitors",
        "outputs": report.outputs,
    }
    return (EXIT_OK if report.status == "completed" else EXIT_CANCELLED), summary


_EXIT_CODES: Final[tuple[tuple[type[Exception], int], ...]] = (
    (OutputExistsError, EXIT_OUTPUT_EXISTS),
    (InferenceDeviceError, EXIT_DEVICE),
    (VideoSourceNotFoundError, EXIT_INPUT),
    (VideoOpenError, EXIT_INPUT),
    (ModelWeightsError, EXIT_INPUT),
    (OptionalDependencyError, EXIT_INPUT),
    (LiveSourceUnavailableError, EXIT_FAILURE),
    (VideoDecodeError, EXIT_FAILURE),
    (TimestampError, EXIT_FAILURE),
    (DetectionError, EXIT_FAILURE),
    (ValueError, EXIT_USAGE),
)


def exit_code_for(error: Exception) -> int:
    for error_type, code in _EXIT_CODES:
        if isinstance(error, error_type):
            return code
    return EXIT_FAILURE


def _install_termination_handler(cancel: threading.Event) -> None:
    """SIGTERM requests a graceful stop (Ctrl+C raises KeyboardInterrupt as usual)."""
    if threading.current_thread() is not threading.main_thread():
        return
    sigterm = getattr(signal, "SIGTERM", None)
    if sigterm is not None:
        signal.signal(sigterm, lambda _signum, _frame: cancel.set())


def main(argv: Sequence[str] | None = None) -> int:
    try:
        settings = load_settings(env_file=default_env_file())
    except (ValidationError, ProjectRootNotFoundError) as exc:
        print(f"error: invalid settings: {exc}", file=sys.stderr)
        return EXIT_USAGE
    configure_logging(settings.log_level)
    args = build_parser(settings).parse_args(argv)

    cancel = threading.Event()
    _install_termination_handler(cancel)
    try:
        code, result = _run_command(args, cancel)
    except KeyboardInterrupt:
        print("cancelled", file=sys.stderr)
        return EXIT_CANCELLED
    except (DeleverVisitorsError, ValueError, OSError) as exc:
        # Expected failures: a clear message, no traceback. Anything else is a
        # bug and propagates with its traceback (exit status 1).
        print(f"error: {exc}", file=sys.stderr)
        return exit_code_for(exc)
    print(json.dumps(result, indent=2, default=str))
    return code
