"""Tracking JSONL contracts (domain.tracks): validation, derived points, round trips."""

from typing import Any

import pytest
from pydantic import ValidationError

from delever_visitors.domain.frame_observations import (
    FRAME_RECORD_SCHEMA_VERSION,
    parse_frame_record,
)
from delever_visitors.domain.observations import BoundingBox
from delever_visitors.domain.tracks import (
    NormalizedPoint,
    TrackedFrameRecord,
    TrackObservation,
    TrackStatus,
    TrackSummary,
    dump_track_summary,
    dump_tracked_frame_record,
    parse_track_summary,
    parse_tracked_frame_record,
)

BOX = BoundingBox(x_min=0.2, y_min=0.3, x_max=0.4, y_max=0.9)


def observed(
    *,
    track_id: str = "G421-1",
    ts_ms: int = 1_000,
    first: int = 500,
    status: TrackStatus = "confirmed",
    confidence: float | None = 0.8,
    count: int = 3,
) -> TrackObservation:
    return TrackObservation.build(
        track_id=track_id,
        status=status,
        position_source="observed",
        bbox=BOX,
        confidence=confidence,
        ts_ms=ts_ms,
        first_observed_ts_ms=first,
        last_observed_ts_ms=ts_ms,
        observation_count=count,
    )


def predicted(*, track_id: str = "G421-2", ts_ms: int = 1_000, last: int = 700) -> TrackObservation:
    return TrackObservation.build(
        track_id=track_id,
        status="lost",
        position_source="predicted",
        bbox=BOX,
        confidence=None,
        ts_ms=ts_ms,
        first_observed_ts_ms=200,
        last_observed_ts_ms=last,
        observation_count=4,
    )


def frame(*tracks: TrackObservation, ts_ms: int = 1_000, detections: int = 3) -> TrackedFrameRecord:
    return TrackedFrameRecord(
        run_id="trk1",
        camera_id="G421",
        source_run_id="det1",
        frame_index=30,
        ts_ms=ts_ms,
        ts_source="pts",
        frame_width=1920,
        frame_height=1072,
        detection_count=detections,
        tracks=tracks,
    )


def summary(**overrides: Any) -> TrackSummary:
    values: dict[str, Any] = {
        "run_id": "trk1",
        "camera_id": "G421",
        "track_id": "G421-1",
        "confirmed": True,
        "end_reason": "expired",
        "first_observed_ts_ms": 1_000,
        "last_observed_ts_ms": 4_000,
        "observed_duration_ms": 3_000,
        "first_frame_index": 30,
        "last_frame_index": 120,
        "observation_count": 25,
        "low_confidence_observations": 2,
        "lost_episodes": 1,
        "recoveries": 1,
        "longest_gap_ms": 400,
        "mean_confidence": 0.7,
        "first_bottom_center": NormalizedPoint(x=0.3, y=0.9),
        "last_bottom_center": NormalizedPoint(x=0.5, y=0.95),
    }
    values.update(overrides)
    return TrackSummary(**values)


def test_observation_derives_points_and_age() -> None:
    track = observed()

    assert track.center.x == pytest.approx(0.3)
    assert track.center.y == pytest.approx(0.6)
    assert track.bottom_center.x == pytest.approx(0.3)
    assert track.bottom_center.y == pytest.approx(0.9)
    assert track.age_ms == 500
    assert track.observed


def test_frame_record_round_trips_through_jsonl() -> None:
    record = frame(observed(), predicted())

    line = dump_tracked_frame_record(record)

    assert "\n" not in line
    assert parse_tracked_frame_record(line) == record
    assert record.observed_tracks == (record.tracks[0],)
    assert record.visible_confirmed == 1


def test_frame_without_tracks_is_a_valid_record() -> None:
    record = frame(detections=0)

    assert parse_tracked_frame_record(dump_tracked_frame_record(record)).tracks == ()
    assert record.visible_confirmed == 0


def test_predicted_positions_are_not_visible_tracks() -> None:
    record = frame(predicted())

    assert record.observed_tracks == ()
    assert record.visible_confirmed == 0


@pytest.mark.parametrize(
    "build",
    [
        lambda: observed(confidence=None),
        lambda: observed(status="lost"),
        lambda: TrackObservation.build(
            track_id="G421-2",
            status="lost",
            position_source="predicted",
            bbox=BOX,
            confidence=0.5,
            ts_ms=1_000,
            first_observed_ts_ms=200,
            last_observed_ts_ms=700,
            observation_count=4,
        ),
        lambda: TrackObservation.build(
            track_id="G421-2",
            status="confirmed",
            position_source="predicted",
            bbox=BOX,
            confidence=None,
            ts_ms=1_000,
            first_observed_ts_ms=200,
            last_observed_ts_ms=700,
            observation_count=4,
        ),
        lambda: observed(first=2_000),  # last observation before the first
        lambda: observed(count=0),
        lambda: observed(track_id="has space"),
    ],
)
def test_inconsistent_observations_are_rejected(build: Any) -> None:
    with pytest.raises(ValidationError):
        build()


def test_points_must_match_the_box() -> None:
    data = observed().model_dump()
    data["bottom_center"] = {"x": 0.3, "y": 0.5}

    with pytest.raises(ValidationError, match="bottom_center"):
        TrackObservation.model_validate(data)


def test_coordinates_must_be_normalized() -> None:
    with pytest.raises(ValidationError):
        NormalizedPoint(x=1.2, y=0.5)
    with pytest.raises(ValidationError):
        NormalizedPoint(x=float("nan"), y=0.5)


@pytest.mark.parametrize(
    ("tracks", "ts_ms", "detections", "message"),
    [
        ((observed(), observed()), 1_000, 3, "more than once"),
        ((observed(),), 1_000, 0, "more observed tracks"),
        ((observed(ts_ms=1_000),), 1_100, 3, "age_ms"),
        ((predicted(last=1_000),), 1_000, 3, "predicted position"),
        ((observed(first=500, ts_ms=1_000),), 400, 3, "first_observed"),
    ],
)
def test_frame_record_checks_its_tracks(
    tracks: tuple[TrackObservation, ...], ts_ms: int, detections: int, message: str
) -> None:
    with pytest.raises(ValidationError, match=message):
        frame(*tracks, ts_ms=ts_ms, detections=detections)


def test_observed_track_must_be_seen_in_this_frame() -> None:
    track = observed(ts_ms=1_000)
    data = frame(track).model_dump()
    data["ts_ms"] = 1_500
    data["tracks"][0]["age_ms"] = 1_000  # consistent age, stale last observation

    with pytest.raises(ValidationError, match="last_observed_ts_ms == ts_ms"):
        TrackedFrameRecord.model_validate(data)


def test_track_summary_round_trips() -> None:
    value = summary()

    assert parse_track_summary(dump_track_summary(value)) == value


@pytest.mark.parametrize(
    "overrides",
    [
        {"observed_duration_ms": 2_000},
        {"recoveries": 2},
        {"low_confidence_observations": 30},
        {"end_reason": "unconfirmed"},
        {"last_frame_index": 10},
        {"end_reason": "left_the_restaurant"},
    ],
)
def test_inconsistent_summaries_are_rejected(overrides: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        summary(**overrides)


def test_detection_records_keep_their_schema() -> None:
    # Stage 3.5 observation files are the input of `track-replay`; they must
    # keep parsing unchanged (schema 1.0, empty frames included).
    line = (
        '{"schema_version":"1.0","run_id":"g421_cal_20180307_1650_cpu_0_60","camera_id":"G421",'
        '"frame_index":0,"ts_ms":0,"ts_source":"pts","frame_width":1920,"frame_height":1072,'
        '"detections":[{"class_label":"person","confidence":0.89,"bbox":{"x_min":0.21,'
        '"y_min":0.47,"x_max":0.36,"y_max":0.99},"model_version":"yolo11n@0ebbc80d4a76"}]}'
    )
    empty = line.split(',"detections"')[0] + ',"detections":[]}'

    assert FRAME_RECORD_SCHEMA_VERSION == "1.0"
    assert len(parse_frame_record(line).detections) == 1
    assert parse_frame_record(empty).detections == ()
