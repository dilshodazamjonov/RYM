"""Tracking outputs: locations and the tracking report.

Layout (relative to the output directory, default `outputs/`):

    tracks/<run_id>/<camera_id>.jsonl                one TrackedFrameRecord per processed frame
    tracks/<run_id>/<camera_id>.summaries.jsonl      one TrackSummary per track
    reports/<run_id>/<camera_id>.tracking.json       tracking report (any status)
    videos/<run_id>/<camera_id>.tracking.mp4         optional annotated video

Direct video tracking also writes the detection outputs of `detect`
(`observations/...jsonl`, `reports/<run_id>/<camera_id>.json`), so the same
detections can be replayed later with other tracking settings without
running the model again.

The completion rule of the detection export applies (`AtomicJsonlWriter` in
`vision/export/observations.py`): files are written as
`.partial` and renamed only when the run completed; existing outputs are
never replaced without `overwrite`.
"""

import os
from datetime import datetime
from pathlib import Path
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict

from delever_visitors.core.errors import OutputExistsError
from delever_visitors.vision.export.observations import safe_path_component
from delever_visitors.vision.export.report import RunStatus, SamplingSummary
from delever_visitors.vision.tracking.config import SHORT_LIVED_TRACK_MS, ImageSizeSource
from delever_visitors.vision.tracking.lifecycle import DURATION_BUCKET_EDGES_MS, TrackingStats

TRACK_IDS_NOTE: Final = (
    "track IDs are anonymous tracker identities, not visitors: one person can receive "
    "several IDs (missed detections, long occlusion) and an ID can pass to another person "
    "in crowded scenes; counting visitors needs Stage 4B logic"
)


class TrackingPaths:
    """Output files of one tracking run and camera."""

    def __init__(self, output_dir: Path, run_id: str, camera_id: str) -> None:
        run = safe_path_component("run_id", run_id)
        camera = safe_path_component("camera_id", camera_id)
        tracks_dir = output_dir / "tracks" / run
        videos_dir = output_dir / "videos" / run
        self.frames = tracks_dir / f"{camera}.jsonl"
        self.frames_partial = tracks_dir / f"{camera}.jsonl.partial"
        self.summaries = tracks_dir / f"{camera}.summaries.jsonl"
        self.summaries_partial = tracks_dir / f"{camera}.summaries.jsonl.partial"
        self.report = output_dir / "reports" / run / f"{camera}.tracking.json"
        self.annotated_video = videos_dir / f"{camera}.tracking.mp4"
        self.annotated_video_partial = videos_dir / f"{camera}.tracking.partial.mp4"

    def existing(self) -> list[Path]:
        candidates = (
            self.frames,
            self.frames_partial,
            self.summaries,
            self.summaries_partial,
            self.report,
            self.annotated_video,
            self.annotated_video_partial,
        )
        return [path for path in candidates if path.exists()]

    def refuse_existing(self) -> None:
        existing = self.existing()
        if existing:
            names = ", ".join(str(path) for path in existing)
            raise OutputExistsError(
                f"Tracking output already exists ({names}). A '.partial' file means an earlier "
                "run was interrupted or is still running. Use --overwrite to replace it."
            )

    def prepare(self, *, overwrite: bool) -> None:
        """Refuse existing outputs unless `overwrite`, then remove them and create directories."""
        if not overwrite:
            self.refuse_existing()
        for path in self.existing():
            path.unlink()
        for directory in {self.frames.parent, self.report.parent}:
            directory.mkdir(parents=True, exist_ok=True)


# --- Report --------------------------------------------------------------------------


class _Report(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", protected_namespaces=())


TrackingMode = Literal["replay", "video"]


class TrackingSource(_Report):
    """Where the detections came from (provenance)."""

    mode: TrackingMode
    camera_id: str
    # The detection run whose boxes were tracked.
    source_run_id: str | None
    observations_file: str | None
    observations_sha256: str | None
    detection_report: str | None
    video: str | None
    model_version: str | None
    detection_confidence_threshold: float | None
    detection_image_size: int | None
    detection_image_size_source: ImageSizeSource | None
    detection_device: str | None
    records_read: int
    records_skipped: int
    min_detection_confidence: float | None


class TrackingParameters(_Report):
    tracker: Literal["bytetrack"] = "bytetrack"
    implementation: str
    high_threshold: float
    low_threshold: float
    new_track_threshold: float
    match_threshold: float
    fuse_score: bool
    lost_track_ms: int
    include_predicted: bool
    sampling: SamplingSummary
    confirmation_rule: str = (
        "a track starts tentative and is confirmed when matched again in the next processed "
        "frame; tracks started in the first processed frame are confirmed at once"
    )
    expiry_rule: str = (
        "a track not observed for more than lost_track_ms of video time is removed before "
        "the next frame is associated; ByteTrack's frame-count buffer is disabled"
    )


class TrackCounts(_Report):
    track_ids_created: int
    confirmed_track_ids: int
    # IDs never confirmed (created minus confirmed), whatever ended them; mostly
    # single-frame boxes. A tentative track still open at the run end counts here.
    unconfirmed_track_ids: int
    short_lived_confirmed: int
    short_lived_threshold_ms: int = SHORT_LIVED_TRACK_MS
    # End reasons; together they add up to track_ids_created.
    ended_unconfirmed: int
    ended_expired: int
    ended_merged_duplicate: int
    active_at_end: int
    tracks_lost_at_least_once: int
    tracks_recovered: int
    note: str = TRACK_IDS_NOTE


class DurationBucket(_Report):
    min_ms: int
    max_ms: int | None
    count: int


class TrackDurations(_Report):
    measured_on: str = "confirmed tracks: last minus first observation, video time"
    tracks: int
    mean_ms: float | None
    max_ms: int | None
    buckets: tuple[DurationBucket, ...]


class TrackingDiagnostics(_Report):
    frames_processed: int
    frames_with_detections: int
    frames_without_detections: int
    detections_total: int
    detections_high: int
    detections_low: int
    detections_below_low: int
    observed_track_entries: int
    predicted_track_entries: int
    low_confidence_matches: int
    mean_visible_confirmed_tracks: float | None
    max_visible_confirmed_tracks: int
    lost_episodes: int
    recoveries: int
    first_ts_ms: int | None
    last_ts_ms: int | None
    covered_ms: int | None
    gap_ms_min: int | None
    gap_ms_max: int | None
    gaps_longer_than_lost_track_ms: int


class TrackingPerformance(_Report):
    """Measured on the machine that ran the tracker."""

    tracking_ms_total: float
    tracking_ms_mean: float | None
    tracking_ms_max: float | None
    wall_time_s: float
    # Processed frames per wall-clock second, including decoding and inference.
    end_to_end_fps: float | None
    detection_inference_ms_mean: float | None


class TrackingReport(_Report):
    schema_version: Literal["1.0"] = "1.0"
    run_id: str
    camera_id: str
    status: RunStatus
    end_reason: str | None
    error: str | None
    started_at_utc: datetime
    finished_at_utc: datetime
    source: TrackingSource
    parameters: TrackingParameters
    counts: TrackCounts
    durations: TrackDurations
    diagnostics: TrackingDiagnostics
    performance: TrackingPerformance
    outputs: dict[str, str]
    warnings: tuple[str, ...] = ()


def _round(value: float | None) -> float | None:
    return None if value is None else round(value, 3)


def counts_from(stats: TrackingStats, *, active_at_end: int) -> TrackCounts:
    return TrackCounts(
        track_ids_created=stats.tracks_created,
        confirmed_track_ids=stats.tracks_confirmed,
        unconfirmed_track_ids=stats.tracks_created - stats.tracks_confirmed,
        short_lived_confirmed=stats.short_lived_confirmed,
        ended_unconfirmed=stats.ended_unconfirmed,
        ended_expired=stats.ended_expired,
        ended_merged_duplicate=stats.ended_merged,
        active_at_end=active_at_end,
        tracks_lost_at_least_once=stats.tracks_lost_at_least_once,
        tracks_recovered=stats.tracks_recovered,
    )


def durations_from(stats: TrackingStats) -> TrackDurations:
    lower = (0, *DURATION_BUCKET_EDGES_MS)
    upper: tuple[int | None, ...] = (*DURATION_BUCKET_EDGES_MS, None)
    buckets = tuple(
        DurationBucket(min_ms=low, max_ms=high, count=count)
        for low, high, count in zip(lower, upper, stats.duration_buckets, strict=True)
    )
    return TrackDurations(
        tracks=stats.tracks_confirmed,
        mean_ms=_round(stats.confirmed_duration_mean_ms),
        max_ms=stats.confirmed_duration_max_ms,
        buckets=buckets,
    )


def diagnostics_from(stats: TrackingStats) -> TrackingDiagnostics:
    return TrackingDiagnostics(
        frames_processed=stats.frames_processed,
        frames_with_detections=stats.frames_with_detections,
        frames_without_detections=stats.frames_without_detections,
        detections_total=stats.detections_total,
        detections_high=stats.detections_high,
        detections_low=stats.detections_low,
        detections_below_low=stats.detections_below_low,
        observed_track_entries=stats.observed_entries,
        predicted_track_entries=stats.predicted_entries,
        low_confidence_matches=stats.low_confidence_matches,
        mean_visible_confirmed_tracks=_round(stats.mean_visible_confirmed),
        max_visible_confirmed_tracks=stats.visible_confirmed_max,
        lost_episodes=stats.lost_episodes,
        recoveries=stats.recoveries,
        first_ts_ms=stats.first_ts_ms,
        last_ts_ms=stats.last_ts_ms,
        covered_ms=stats.covered_ms,
        gap_ms_min=stats.gap_ms_min,
        gap_ms_max=stats.gap_ms_max,
        gaps_longer_than_lost_track_ms=stats.gaps_longer_than_lost_track_ms,
    )


def performance_from(
    stats: TrackingStats, *, wall_time_s: float, detection_inference_ms_mean: float | None
) -> TrackingPerformance:
    end_to_end = stats.frames_processed / wall_time_s if wall_time_s > 0 else None
    return TrackingPerformance(
        tracking_ms_total=round(stats.tracking_ms_total, 3),
        tracking_ms_mean=_round(stats.tracking_ms_mean),
        tracking_ms_max=_round(stats.tracking_ms_max),
        wall_time_s=round(wall_time_s, 3),
        end_to_end_fps=_round(end_to_end) if stats.frames_processed else None,
        detection_inference_ms_mean=_round(detection_inference_ms_mean),
    )


def write_tracking_report(report: TrackingReport, path: Path) -> None:
    """Write atomically (temporary file, then rename)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.tmp")
    temporary.write_text(report.model_dump_json(indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, path)
