"""Run summary written next to the observations (`reports/<run_id>/<camera_id>.json`).

Separates the *source timeline* (what part of the recording was covered, in
video milliseconds) from *processing performance* (wall-clock time on this
machine). Performance numbers are measurements of the run that produced the
report, never estimates.
"""

import os
from datetime import datetime
from pathlib import Path
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict

from delever_visitors.vision.frames import MetadataCheck, SourceMetadata

RunStatus = Literal["completed", "failed", "cancelled"]


class _Report(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", protected_namespaces=())


class SamplingSummary(_Report):
    target_fps: float | None
    start_ms: int | None
    end_ms: int | None
    max_frames: int | None


class InferenceSummary(_Report):
    weights_file: str
    model_version: str
    requested_device: str
    device: str
    half_precision: bool
    confidence_threshold: float
    iou_threshold: float
    image_size: int
    person_class_ids: tuple[int, ...]


class TimingSummary(_Report):
    mode: str
    quality: str
    frames: int
    from_pts: int
    from_frame_index: int
    from_monotonic_clock: int
    fallbacks: int
    missing_pts: int
    non_increasing_pts: int
    adjusted_for_monotonicity: int


class SourceTimelineSummary(_Report):
    """Video time, independent of processing speed."""

    first_decoded_ts_ms: int | None
    last_decoded_ts_ms: int | None
    first_processed_ts_ms: int | None
    last_processed_ts_ms: int | None
    covered_ms: int | None


RAW_DETECTIONS_NOTE: Final = (
    "raw person boxes summed over processed frames: one visitor visible in N processed "
    "frames counts N times; this is not a visitor count (that needs tracking, Stage 4)"
)


class ProcessingSummary(_Report):
    """Measured on the machine that ran the worker."""

    frames_decoded: int
    frames_processed: int
    frames_skipped: int
    duplicate_frames_skipped: int
    live_frames_dropped: int
    live_reconnects: int
    raw_person_detections: int
    raw_person_detections_note: str = RAW_DETECTIONS_NOTE
    frames_with_detections: int
    frames_without_detections: int
    mean_detections_per_processed_frame: float | None
    max_detections_in_one_frame: int
    rejected_detections: int
    wall_time_s: float
    decode_fps: float | None
    effective_processing_fps: float | None
    inference_calls: int
    inference_ms_total: float
    inference_ms_mean: float | None
    inference_ms_min: float | None
    inference_ms_max: float | None


class RunReport(_Report):
    # 1.1: reported metadata renamed to reported_*, metadata_check and
    # detection statistics added.
    schema_version: Literal["1.1"] = "1.1"
    run_id: str
    camera_id: str
    status: RunStatus
    end_reason: str | None
    error: str | None
    started_at_utc: datetime
    finished_at_utc: datetime
    source: SourceMetadata
    metadata_check: MetadataCheck
    sampling: SamplingSummary
    inference: InferenceSummary | None
    timing: TimingSummary | None
    timeline: SourceTimelineSummary
    processing: ProcessingSummary
    outputs: dict[str, str]
    warnings: tuple[str, ...] = ()


def write_report(report: RunReport, path: Path) -> None:
    """Write atomically (temporary file, then rename)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.tmp")
    temporary.write_text(report.model_dump_json(indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, path)
