"""Anonymous person tracks: the JSONL contracts written by the tracking stage (Stage 4A).

Two files are written per run and camera:

* **Frame records** (`TrackedFrameRecord`), one per processed frame, including
  frames without detections or tracks. Each lists the tracks *observed* in
  that frame (matched to a detection) and, optionally, the *predicted* boxes
  of tracks that are temporarily lost.

      {"schema_version": "1.0", "run_id": "g421_track1", "camera_id": "G421",
       "source_run_id": "g421_track1", "frame_index": 6240, "ts_ms": 208000,
       "ts_source": "pts", "frame_width": 1920, "frame_height": 1072,
       "detection_count": 9,
       "tracks": [{"track_id": "G421-17", "status": "confirmed",
                   "position_source": "observed",
                   "bbox": {"x_min": 0.16, "y_min": 0.42, "x_max": 0.30, "y_max": 0.99},
                   "confidence": 0.81,
                   "center": {"x": 0.23, "y": 0.705},
                   "bottom_center": {"x": 0.23, "y": 0.99},
                   "first_observed_ts_ms": 201300, "last_observed_ts_ms": 208000,
                   "age_ms": 6700, "observation_count": 66}]}

* **Track summaries** (`TrackSummary`), one per track, written when the track
  ends (or when the run ends).

Semantics
---------
* `track_id` is an anonymous tracker identity, unique within one `run_id` and
  `camera_id` and never reused there. It is **not** a visitor: one person can
  receive several track IDs (missed detections, long occlusion) and an ID can
  move to another person in crowded scenes. No appearance, face or biometric
  information is used or stored.
* `position_source = "observed"`: the box is the detector's box for this frame
  and `confidence` is the detection confidence. `"predicted"`: the tracker's
  motion estimate for a lost track; `confidence` is null and the entry must
  never be counted as a sighting.
* `status`: `tentative` (seen once, not yet confirmed), `confirmed`, or
  `lost` (confirmed earlier, not matched in this frame). A lost track is not a
  departure; tracks that end are reported in the summaries with an
  `end_reason`, which describes the tracker, not the person.
* Times are run-timeline milliseconds from the observation records
  (`frame_observations`); `age_ms` is `ts_ms - first_observed_ts_ms`.
* Boxes and points use the normalised coordinates of `domain.observations`.
  `bottom_center` is the ground-contact anchor for later floor geometry.
"""

import math
from typing import Annotated, Final, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, Strict, model_validator

from delever_visitors.domain.frame_observations import PixelSize, TimestampSource
from delever_visitors.domain.observations import BoundingBox
from delever_visitors.domain.primitives import (
    Confidence,
    DurationMs,
    FrameIndex,
    Identifier,
    NormalizedCoordinate,
    TimestampMs,
)

TRACK_RECORD_SCHEMA_VERSION: Final = "1.0"
TRACK_SUMMARY_SCHEMA_VERSION: Final = "1.0"

TrackStatus = Literal["tentative", "confirmed", "lost"]
PositionSource = Literal["observed", "predicted"]
# unconfirmed: a tentative track that was not matched again (never confirmed).
# expired: not observed for longer than the lost-track retention (video time).
# merged_duplicate: dropped by the tracker as a duplicate of an overlapping track.
# run_ended: still active when the run finished.
TrackEndReason = Literal["unconfirmed", "expired", "merged_duplicate", "run_ended"]

Count = Annotated[int, Strict(), Field(ge=0)]
PositiveCount = Annotated[int, Strict(), Field(ge=1)]

# Points are derived from the box; JSON round trips keep floats exact, so the
# tolerance only absorbs the arithmetic of the producer.
_POINT_TOLERANCE: Final = 1e-9


class NormalizedPoint(BaseModel):
    """A point in normalised frame coordinates (x right, y down, both in [0, 1])."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    x: NormalizedCoordinate
    y: NormalizedCoordinate


def box_center(box: BoundingBox) -> NormalizedPoint:
    return NormalizedPoint(x=(box.x_min + box.x_max) / 2.0, y=(box.y_min + box.y_max) / 2.0)


def box_bottom_center(box: BoundingBox) -> NormalizedPoint:
    x, y = box.bottom_center
    return NormalizedPoint(x=x, y=y)


def _same_point(a: NormalizedPoint, b: NormalizedPoint) -> bool:
    return math.isclose(a.x, b.x, abs_tol=_POINT_TOLERANCE) and math.isclose(
        a.y, b.y, abs_tol=_POINT_TOLERANCE
    )


class TrackObservation(BaseModel):
    """One track in one processed frame (see the module docstring)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    track_id: Identifier
    status: TrackStatus
    position_source: PositionSource
    bbox: BoundingBox
    confidence: Confidence | None
    center: NormalizedPoint
    bottom_center: NormalizedPoint
    first_observed_ts_ms: TimestampMs
    last_observed_ts_ms: TimestampMs
    age_ms: DurationMs
    # Frames in which the track was matched to a detection, up to this frame.
    observation_count: PositiveCount

    @classmethod
    def build(
        cls,
        *,
        track_id: str,
        status: TrackStatus,
        position_source: PositionSource,
        bbox: BoundingBox,
        confidence: float | None,
        ts_ms: int,
        first_observed_ts_ms: int,
        last_observed_ts_ms: int,
        observation_count: int,
    ) -> Self:
        """Derive the centre, bottom-centre and age from the box and frame time."""
        return cls(
            track_id=track_id,
            status=status,
            position_source=position_source,
            bbox=bbox,
            confidence=confidence,
            center=box_center(bbox),
            bottom_center=box_bottom_center(bbox),
            first_observed_ts_ms=first_observed_ts_ms,
            last_observed_ts_ms=last_observed_ts_ms,
            age_ms=ts_ms - first_observed_ts_ms,
            observation_count=observation_count,
        )

    @model_validator(mode="after")
    def check_consistency(self) -> Self:
        if self.position_source == "observed":
            if self.confidence is None:
                raise ValueError("an observed position needs the detection confidence")
            if self.status == "lost":
                raise ValueError("a lost track has no observed position")
        else:
            if self.confidence is not None:
                raise ValueError("a predicted position has no detection confidence")
            if self.status != "lost":
                raise ValueError("only lost tracks have predicted positions")
        if self.last_observed_ts_ms < self.first_observed_ts_ms:
            raise ValueError("last_observed_ts_ms must not precede first_observed_ts_ms")
        if not _same_point(self.center, box_center(self.bbox)):
            raise ValueError("center does not match the bounding box")
        if not _same_point(self.bottom_center, box_bottom_center(self.bbox)):
            raise ValueError("bottom_center does not match the bounding box")
        return self

    @property
    def observed(self) -> bool:
        return self.position_source == "observed"


class TrackedFrameRecord(BaseModel):
    """All tracks of one processed frame (one JSONL line)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: Literal["1.0"] = TRACK_RECORD_SCHEMA_VERSION
    # The tracking run; `source_run_id` is the detection run whose boxes were
    # used (equal for direct video tracking, usually different for replay).
    run_id: Identifier
    camera_id: Identifier
    source_run_id: Identifier
    frame_index: FrameIndex
    ts_ms: TimestampMs
    ts_source: TimestampSource
    frame_width: PixelSize
    frame_height: PixelSize
    # Detections in the input frame record (all confidences).
    detection_count: Count
    tracks: tuple[TrackObservation, ...] = ()

    @model_validator(mode="after")
    def check_tracks(self) -> Self:
        ids = [track.track_id for track in self.tracks]
        if len(ids) != len(set(ids)):
            raise ValueError("a track_id appears more than once in one frame")
        if sum(1 for track in self.tracks if track.observed) > self.detection_count:
            raise ValueError("more observed tracks than detections in the frame")
        for track in self.tracks:
            if track.first_observed_ts_ms > self.ts_ms:
                raise ValueError("first_observed_ts_ms is after the frame time")
            if track.age_ms != self.ts_ms - track.first_observed_ts_ms:
                raise ValueError("age_ms must equal ts_ms - first_observed_ts_ms")
            if track.observed and track.last_observed_ts_ms != self.ts_ms:
                raise ValueError("an observed track must have last_observed_ts_ms == ts_ms")
            if not track.observed and track.last_observed_ts_ms >= self.ts_ms:
                raise ValueError("a predicted position must follow the last observation")
        return self

    @property
    def observed_tracks(self) -> tuple[TrackObservation, ...]:
        return tuple(track for track in self.tracks if track.observed)

    @property
    def visible_confirmed(self) -> int:
        """Confirmed tracks matched to a detection in this frame (predictions excluded)."""
        return sum(1 for track in self.tracks if track.observed and track.status == "confirmed")


class TrackSummary(BaseModel):
    """Life of one track, written once when it ends (one JSONL line)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: Literal["1.0"] = TRACK_SUMMARY_SCHEMA_VERSION
    run_id: Identifier
    camera_id: Identifier
    track_id: Identifier
    confirmed: bool
    end_reason: TrackEndReason
    first_observed_ts_ms: TimestampMs
    last_observed_ts_ms: TimestampMs
    # last - first observation: how long the tracker followed it (not a dwell time).
    observed_duration_ms: DurationMs
    first_frame_index: FrameIndex
    last_frame_index: FrameIndex
    observation_count: PositiveCount
    # Observations matched to a detection below the high-confidence threshold.
    low_confidence_observations: Count
    lost_episodes: Count
    recoveries: Count
    # Largest video-time gap between two consecutive observations.
    longest_gap_ms: DurationMs
    mean_confidence: Confidence
    first_bottom_center: NormalizedPoint
    last_bottom_center: NormalizedPoint

    @model_validator(mode="after")
    def check_consistency(self) -> Self:
        if self.last_observed_ts_ms < self.first_observed_ts_ms:
            raise ValueError("last_observed_ts_ms must not precede first_observed_ts_ms")
        if self.observed_duration_ms != self.last_observed_ts_ms - self.first_observed_ts_ms:
            raise ValueError("observed_duration_ms must equal last - first observation")
        if self.last_frame_index < self.first_frame_index:
            raise ValueError("last_frame_index must not precede first_frame_index")
        if self.low_confidence_observations > self.observation_count:
            raise ValueError("more low-confidence observations than observations")
        if self.recoveries > self.lost_episodes:
            raise ValueError("a track cannot recover more often than it was lost")
        if self.end_reason == "unconfirmed" and self.confirmed:
            raise ValueError("a confirmed track cannot end as unconfirmed")
        return self


def parse_tracked_frame_record(line: str | bytes) -> TrackedFrameRecord:
    """Validate one JSONL line of the tracking export."""
    return TrackedFrameRecord.model_validate_json(line)


def dump_tracked_frame_record(record: TrackedFrameRecord) -> str:
    """Compact single-line JSON; every field is always written."""
    return record.model_dump_json()


def parse_track_summary(line: str | bytes) -> TrackSummary:
    return TrackSummary.model_validate_json(line)


def dump_track_summary(summary: TrackSummary) -> str:
    return summary.model_dump_json()
