"""Tracker-independent lifecycle bookkeeping and tracking diagnostics.

`TrackBook` turns a `TrackerStep` (what the algorithm says about one frame)
into a `TrackedFrameRecord` and, for tracks that ended, `TrackSummary`
records. It checks the tracker's output instead of trusting it: a track
number may not be reused, a detection may belong to at most one track, a
track must be observed before it can be lost, and every active track must be
reported each frame. Violations raise `TrackingError`.

Only observations (matches to a detection) change first/last observation
times and counts; predicted positions of lost tracks never do.

Memory is bounded by the number of *active* tracks: summaries are emitted as
tracks end, and the report statistics are counters and a fixed histogram.
"""

from dataclasses import dataclass, field
from typing import Final

from delever_visitors.core.errors import TrackingError
from delever_visitors.domain.frame_observations import FrameObservationRecord
from delever_visitors.domain.observations import BoundingBox
from delever_visitors.domain.tracks import (
    NormalizedPoint,
    TrackedFrameRecord,
    TrackEndReason,
    TrackObservation,
    TrackStatus,
    TrackSummary,
    box_bottom_center,
)
from delever_visitors.vision.tracking.base import TrackerStep
from delever_visitors.vision.tracking.config import SHORT_LIVED_TRACK_MS, TrackingConfig

# Upper bounds (exclusive) of the duration histogram buckets, in ms; the last
# bucket is open-ended.
DURATION_BUCKET_EDGES_MS: Final = (1_000, 5_000, 10_000, 30_000, 60_000, 300_000)


def track_id_for(camera_id: str, number: int) -> str:
    """Anonymous track identifier, unique within one run and camera."""
    return f"{camera_id}-{number}"


@dataclass
class _ActiveTrack:
    track_id: str
    first_ts_ms: int
    last_ts_ms: int
    first_frame_index: int
    last_frame_index: int
    first_bottom_center: NormalizedPoint
    last_bottom_center: NormalizedPoint
    status: TrackStatus
    confirmed: bool = False
    observations: int = 1
    low_confidence_observations: int = 0
    confidence_sum: float = 0.0
    lost_episodes: int = 0
    recoveries: int = 0
    longest_gap_ms: int = 0


@dataclass
class TrackingStats:
    """Counters for the tracking report (bounded memory)."""

    frames_processed: int = 0
    frames_with_detections: int = 0
    detections_total: int = 0
    detections_high: int = 0
    detections_low: int = 0
    detections_below_low: int = 0
    observed_entries: int = 0
    predicted_entries: int = 0
    low_confidence_matches: int = 0
    visible_confirmed_sum: int = 0
    visible_confirmed_max: int = 0
    tracks_created: int = 0
    tracks_confirmed: int = 0
    ended_unconfirmed: int = 0
    ended_expired: int = 0
    ended_merged: int = 0
    ended_at_run_end: int = 0
    short_lived_confirmed: int = 0
    tracks_lost_at_least_once: int = 0
    tracks_recovered: int = 0
    lost_episodes: int = 0
    recoveries: int = 0
    confirmed_duration_sum_ms: int = 0
    confirmed_duration_max_ms: int | None = None
    duration_buckets: list[int] = field(
        default_factory=lambda: [0] * (len(DURATION_BUCKET_EDGES_MS) + 1)
    )
    first_ts_ms: int | None = None
    last_ts_ms: int | None = None
    gap_ms_min: int | None = None
    gap_ms_max: int | None = None
    gaps_longer_than_lost_track_ms: int = 0
    min_detection_confidence: float | None = None
    tracking_calls: int = 0
    tracking_ms_total: float = 0.0
    tracking_ms_max: float | None = None

    @property
    def frames_without_detections(self) -> int:
        return self.frames_processed - self.frames_with_detections

    @property
    def mean_visible_confirmed(self) -> float | None:
        if not self.frames_processed:
            return None
        return self.visible_confirmed_sum / self.frames_processed

    @property
    def confirmed_duration_mean_ms(self) -> float | None:
        if not self.tracks_confirmed:
            return None
        return self.confirmed_duration_sum_ms / self.tracks_confirmed

    @property
    def tracking_ms_mean(self) -> float | None:
        return self.tracking_ms_total / self.tracking_calls if self.tracking_calls else None

    @property
    def covered_ms(self) -> int | None:
        if self.first_ts_ms is None or self.last_ts_ms is None:
            return None
        return self.last_ts_ms - self.first_ts_ms

    def record_tracking_time(self, milliseconds: float) -> None:
        self.tracking_calls += 1
        self.tracking_ms_total += milliseconds
        if self.tracking_ms_max is None or milliseconds > self.tracking_ms_max:
            self.tracking_ms_max = milliseconds


def duration_bucket(duration_ms: int) -> int:
    for index, edge in enumerate(DURATION_BUCKET_EDGES_MS):
        if duration_ms < edge:
            return index
    return len(DURATION_BUCKET_EDGES_MS)


class TrackBook:
    """Lifecycle accounting for one run and camera (see the module docstring)."""

    def __init__(
        self,
        *,
        run_id: str,
        camera_id: str,
        config: TrackingConfig,
        include_predicted: bool = False,
    ) -> None:
        self._run_id = run_id
        self._camera_id = camera_id
        self._config = config
        self._include_predicted = include_predicted
        self._active: dict[int, _ActiveTrack] = {}
        self._highest_number = 0
        self._source_run_id: str | None = None
        self.stats = TrackingStats()

    @property
    def active_tracks(self) -> int:
        return len(self._active)

    def apply(
        self, record: FrameObservationRecord, step: TrackerStep
    ) -> tuple[TrackedFrameRecord, list[TrackSummary]]:
        """Account for one processed frame; returns its record and the ended tracks."""
        self._check_frame(record)
        ts = record.ts_ms
        summaries: list[TrackSummary] = []
        ended_numbers: set[int] = set()
        for end in step.ended:
            active = self._active.pop(end.number, None)
            if active is None:
                raise TrackingError(f"Tracker ended unknown track {end.number}")
            ended_numbers.add(end.number)
            summaries.append(self._summary(active, end.reason))

        observations: list[TrackObservation] = []
        reported: set[int] = set()
        used_detections: set[int] = set()
        for state in step.tracks:
            if state.number in reported or state.number in ended_numbers:
                raise TrackingError(f"Track {state.number} reported twice in one frame")
            reported.add(state.number)
            if state.detection_index is not None:
                if state.state == "lost":
                    raise TrackingError(f"Track {state.number} is lost but matched a detection")
                index = state.detection_index
                if not 0 <= index < len(record.detections) or index in used_detections:
                    raise TrackingError(f"Track {state.number}: invalid detection index {index}")
                used_detections.add(index)
                detection = record.detections[index]
                active = self._observe(record, state.number, detection.bbox, detection.confidence)
                if state.state == "confirmed" and not active.confirmed:
                    active.confirmed = True
                    self.stats.tracks_confirmed += 1
                active.status = state.state
                observations.append(
                    TrackObservation.build(
                        track_id=active.track_id,
                        status=state.state,
                        position_source="observed",
                        bbox=detection.bbox,
                        confidence=detection.confidence,
                        ts_ms=ts,
                        first_observed_ts_ms=active.first_ts_ms,
                        last_observed_ts_ms=ts,
                        observation_count=active.observations,
                    )
                )
                continue
            known = self._active.get(state.number)
            if known is None:
                raise TrackingError(f"Track {state.number} appeared without an observation")
            if state.state != "lost":
                raise TrackingError(f"Track {state.number} is {state.state} but not observed")
            if known.status != "lost":
                known.lost_episodes += 1
                self.stats.lost_episodes += 1
                if known.lost_episodes == 1:
                    self.stats.tracks_lost_at_least_once += 1
            known.status = "lost"
            if self._include_predicted and state.predicted_box is not None:
                x_min, y_min, x_max, y_max = state.predicted_box
                observations.append(
                    TrackObservation.build(
                        track_id=known.track_id,
                        status="lost",
                        position_source="predicted",
                        bbox=BoundingBox(x_min=x_min, y_min=y_min, x_max=x_max, y_max=y_max),
                        confidence=None,
                        ts_ms=ts,
                        first_observed_ts_ms=known.first_ts_ms,
                        last_observed_ts_ms=known.last_ts_ms,
                        observation_count=known.observations,
                    )
                )
                self.stats.predicted_entries += 1

        missing = set(self._active) - reported
        if missing:
            raise TrackingError(f"Tracker did not report active track(s) {sorted(missing)}")

        tracked = TrackedFrameRecord(
            run_id=self._run_id,
            camera_id=self._camera_id,
            source_run_id=record.run_id,
            frame_index=record.frame_index,
            ts_ms=ts,
            ts_source=record.ts_source,
            frame_width=record.frame_width,
            frame_height=record.frame_height,
            detection_count=len(record.detections),
            tracks=tuple(observations),
        )
        self._count_frame(record, tracked)
        return tracked, summaries

    def finish(self) -> list[TrackSummary]:
        """End every active track (run end); summaries in creation order."""
        numbers = sorted(self._active)
        summaries = [self._summary(self._active[number], "run_ended") for number in numbers]
        self._active.clear()
        return summaries

    # --- internals -----------------------------------------------------------------

    def _check_frame(self, record: FrameObservationRecord) -> None:
        if record.camera_id != self._camera_id:
            raise TrackingError(
                f"Frame of camera {record.camera_id!r} in the tracking run of {self._camera_id!r}"
            )
        if self._source_run_id is None:
            self._source_run_id = record.run_id
        elif record.run_id != self._source_run_id:
            raise TrackingError(
                f"Frames of detection runs {self._source_run_id!r} and {record.run_id!r} "
                "cannot be tracked together"
            )
        last = self.stats.last_ts_ms
        if last is not None and record.ts_ms <= last:
            raise TrackingError(f"Frame timestamps must increase: {record.ts_ms} after {last} ms")

    def _observe(
        self, record: FrameObservationRecord, number: int, box: BoundingBox, confidence: float
    ) -> _ActiveTrack:
        ts = record.ts_ms
        bottom = box_bottom_center(box)
        active = self._active.get(number)
        if active is None:
            if number <= self._highest_number:
                raise TrackingError(f"Track number {number} was already used in this run")
            self._highest_number = number
            active = _ActiveTrack(
                track_id=track_id_for(self._camera_id, number),
                first_ts_ms=ts,
                last_ts_ms=ts,
                first_frame_index=record.frame_index,
                last_frame_index=record.frame_index,
                first_bottom_center=bottom,
                last_bottom_center=bottom,
                status="tentative",
            )
            self._active[number] = active
            self.stats.tracks_created += 1
        else:
            active.longest_gap_ms = max(active.longest_gap_ms, ts - active.last_ts_ms)
            if active.status == "lost":
                active.recoveries += 1
                self.stats.recoveries += 1
                if active.recoveries == 1:
                    self.stats.tracks_recovered += 1
            active.observations += 1
            active.last_ts_ms = ts
            active.last_frame_index = record.frame_index
            active.last_bottom_center = bottom
        active.confidence_sum += confidence
        if confidence < self._config.high_threshold:
            active.low_confidence_observations += 1
            self.stats.low_confidence_matches += 1
        self.stats.observed_entries += 1
        return active

    def _summary(self, track: _ActiveTrack, reason: TrackEndReason) -> TrackSummary:
        duration = track.last_ts_ms - track.first_ts_ms
        stats = self.stats
        if reason == "unconfirmed":
            stats.ended_unconfirmed += 1
        elif reason == "expired":
            stats.ended_expired += 1
        elif reason == "merged_duplicate":
            stats.ended_merged += 1
        else:
            stats.ended_at_run_end += 1
        if track.confirmed:
            stats.confirmed_duration_sum_ms += duration
            if (
                stats.confirmed_duration_max_ms is None
                or duration > stats.confirmed_duration_max_ms
            ):
                stats.confirmed_duration_max_ms = duration
            stats.duration_buckets[duration_bucket(duration)] += 1
            if duration < SHORT_LIVED_TRACK_MS:
                stats.short_lived_confirmed += 1
        return TrackSummary(
            run_id=self._run_id,
            camera_id=self._camera_id,
            track_id=track.track_id,
            confirmed=track.confirmed,
            end_reason=reason,
            first_observed_ts_ms=track.first_ts_ms,
            last_observed_ts_ms=track.last_ts_ms,
            observed_duration_ms=duration,
            first_frame_index=track.first_frame_index,
            last_frame_index=track.last_frame_index,
            observation_count=track.observations,
            low_confidence_observations=track.low_confidence_observations,
            lost_episodes=track.lost_episodes,
            recoveries=track.recoveries,
            longest_gap_ms=track.longest_gap_ms,
            mean_confidence=min(1.0, track.confidence_sum / track.observations),
            first_bottom_center=track.first_bottom_center,
            last_bottom_center=track.last_bottom_center,
        )

    def _count_frame(self, record: FrameObservationRecord, tracked: TrackedFrameRecord) -> None:
        stats = self.stats
        config = self._config
        stats.frames_processed += 1
        if stats.last_ts_ms is not None:
            gap = record.ts_ms - stats.last_ts_ms
            stats.gap_ms_min = gap if stats.gap_ms_min is None else min(stats.gap_ms_min, gap)
            stats.gap_ms_max = gap if stats.gap_ms_max is None else max(stats.gap_ms_max, gap)
            if gap > config.lost_track_ms:
                stats.gaps_longer_than_lost_track_ms += 1
        if stats.first_ts_ms is None:
            stats.first_ts_ms = record.ts_ms
        stats.last_ts_ms = record.ts_ms
        if record.detections:
            stats.frames_with_detections += 1
        for detection in record.detections:
            confidence = detection.confidence
            stats.detections_total += 1
            if config.is_high(confidence):
                stats.detections_high += 1
            elif config.is_low(confidence):
                stats.detections_low += 1
            else:
                stats.detections_below_low += 1
            if stats.min_detection_confidence is None:
                stats.min_detection_confidence = confidence
            else:
                stats.min_detection_confidence = min(stats.min_detection_confidence, confidence)
        visible = tracked.visible_confirmed
        stats.visible_confirmed_sum += visible
        stats.visible_confirmed_max = max(stats.visible_confirmed_max, visible)
