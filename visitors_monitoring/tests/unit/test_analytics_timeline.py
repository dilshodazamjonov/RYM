"""Timeline resolution (as_of_ms) and bucketed time series (domain.analytics)."""

from typing import Any

import pytest

from delever_visitors.core.errors import InvalidQueryError
from delever_visitors.domain.analytics.errors import CameraSelectionRequiredError
from delever_visitors.domain.analytics.projection import project
from delever_visitors.domain.analytics.scope import (
    CameraEventSummary,
    available_cameras,
    latest_event_in_scope,
    require_single_camera,
)
from delever_visitors.domain.analytics.timeline import (
    MAX_BUCKETS,
    bucket_count,
    check_bucket_ms,
    resolve_timeline,
)
from delever_visitors.domain.analytics.timeseries import build_timeseries
from delever_visitors.domain.events import Event, parse_event

RUN = "r1"


def ev(kind: str, ts: int, **fields: Any) -> Event:
    base: dict[str, Any] = {
        "event_id": f"{kind}_{ts}_{fields.get('table_id', fields.get('track_id', ''))}",
        "run_id": RUN,
        "camera_id": fields.pop("camera_id", "hall"),
        "ts_ms": ts,
        "type": kind,
    }
    if kind in {"entered", "exited", "cashier_visited", "track_lost"}:
        base["source"] = "visitor_pipeline"
    else:
        base["source"] = "table_pipeline"
    return parse_event({**base, **fields})


# --- Timeline --------------------------------------------------------------------------------


def test_requested_instant_is_used_as_given() -> None:
    timeline = resolve_timeline(90_000, run_duration_ms=None, latest_event_ms=119_000)

    assert (timeline.as_of_ms, timeline.as_of_source, timeline.as_of_clamped) == (
        90_000,
        "requested",
        False,
    )
    assert timeline.timeline_end_source == "latest_event"
    assert timeline.limitations  # duration unknown is reported


def test_default_instant_prefers_the_run_duration() -> None:
    timeline = resolve_timeline(None, run_duration_ms=300_000, latest_event_ms=119_000)

    assert (timeline.as_of_ms, timeline.as_of_source) == (300_000, "run_duration")
    assert timeline.limitations == []


def test_default_instant_falls_back_to_the_latest_event() -> None:
    timeline = resolve_timeline(None, run_duration_ms=None, latest_event_ms=119_000)

    assert (timeline.as_of_ms, timeline.as_of_source) == (119_000, "latest_event")


def test_request_after_the_known_duration_is_clamped() -> None:
    timeline = resolve_timeline(500_000, run_duration_ms=300_000, latest_event_ms=None)

    assert (timeline.as_of_ms, timeline.as_of_clamped) == (300_000, True)


def test_request_after_the_latest_event_without_duration_is_flagged() -> None:
    timeline = resolve_timeline(200_000, run_duration_ms=None, latest_event_ms=119_000)

    assert timeline.as_of_ms == 200_000
    assert any("after the latest stored event" in note for note in timeline.limitations)


def test_empty_timeline() -> None:
    timeline = resolve_timeline(None, run_duration_ms=None, latest_event_ms=None)

    assert (timeline.as_of_ms, timeline.as_of_source, timeline.timeline_end_ms) == (0, "none", None)


@pytest.mark.parametrize("bad", [-1, True])
def test_invalid_instant_is_rejected(bad: int) -> None:
    with pytest.raises(InvalidQueryError):
        resolve_timeline(bad, run_duration_ms=None, latest_event_ms=None)


# --- Buckets ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("bucket", "as_of", "expected"),
    [(5_000, 0, 1), (5_000, 1, 1), (5_000, 5_000, 1), (5_000, 5_001, 2), (10_000, 300_000, 30)],
)
def test_bucket_count(bucket: int, as_of: int, expected: int) -> None:
    assert bucket_count(bucket, as_of) == expected


@pytest.mark.parametrize("bad", [0, 1_000, 7_000, -5_000])
def test_unsupported_bucket_sizes_are_rejected(bad: int) -> None:
    with pytest.raises(InvalidQueryError, match="bucket_ms"):
        check_bucket_ms(bad, 10_000)


def test_too_many_buckets_are_rejected() -> None:
    with pytest.raises(InvalidQueryError, match="at most"):
        check_bucket_ms(5_000, 5_000 * (MAX_BUCKETS + 1))


# --- Scope -----------------------------------------------------------------------------------


def test_camera_scope_helpers() -> None:
    summaries = [CameraEventSummary("G420", 3, 0, 50_000), CameraEventSummary("G421", 5, 0, 80_000)]

    assert available_cameras(summaries, {}) == ["G420", "G421"]
    assert latest_event_in_scope(summaries, None) == 80_000
    assert latest_event_in_scope(summaries, "G420") == 50_000
    assert latest_event_in_scope(summaries, "nope") is None
    with pytest.raises(CameraSelectionRequiredError):
        require_single_camera(RUN, ["G420", "G421"], None, "a time series")
    require_single_camera(RUN, ["G420", "G421"], "G420", "a time series")
    require_single_camera(RUN, ["hall"], None, "a time series")


# --- Time series -----------------------------------------------------------------------------

TABLE_EVENTS = [
    ev("table_state", 0, table_id="T1", state="occupied"),
    ev("table_state", 10_000, table_id="T1", state="dirty", prev_state="occupied"),
    ev(
        "cleaning_opened",
        20_000,
        table_id="T1",
        incident_id="inc1",
        duration_ms=10_000,
    ),
    ev("cleaning_resolved", 27_000, table_id="T1", incident_id="inc1", duration_ms=17_000),
    ev("table_state", 27_000, table_id="T1", state="clear", prev_state="dirty"),
]
VISITOR_EVENTS = [
    ev("entered", 0, track_id="G1-1", zone_id="door"),
    ev("entered", 9_999, track_id="G1-2", zone_id="door"),
    ev("entered", 10_000, track_id="G1-3", zone_id="door"),  # on a boundary
    ev("cashier_visited", 12_000, track_id="G1-1", zone_id="counter"),
    ev("exited", 25_000, track_id="G1-1", zone_id="door"),
    ev("track_lost", 25_000, track_id="G1-2"),
]


def series(events: list[Event], as_of: int, bucket: int = 10_000) -> Any:
    timeline = resolve_timeline(as_of, run_duration_ms=None, latest_event_ms=None)
    return build_timeseries(events, run_id=RUN, timeline=timeline, inventories={}, bucket_ms=bucket)


def test_counts_use_half_open_buckets_and_a_closed_last_bucket() -> None:
    result = series([*VISITOR_EVENTS, ev("entered", 30_000, track_id="G1-9")], 30_000)

    assert [(b.start_ms, b.end_ms, b.end_inclusive) for b in result.buckets] == [
        (0, 10_000, False),
        (10_000, 20_000, False),
        (20_000, 30_000, True),
    ]
    assert [b.entries for b in result.buckets] == [2, 1, 1]  # 30 000 lands in the last bucket
    assert [b.cashier_visits for b in result.buckets] == [0, 1, 0]
    assert [(b.exits, b.track_lost) for b in result.buckets] == [(0, 0), (0, 0), (1, 1)]


def test_state_values_are_taken_at_bucket_ends() -> None:
    result = series(TABLE_EVENTS, 30_000)

    # end 10 000 includes the dirty transition at 10 000; end 20 000 the opening.
    assert [b.dirty_tables for b in result.buckets] == [1, 1, 0]
    assert [b.occupied_tables for b in result.buckets] == [0, 0, 0]
    assert [b.active_incidents for b in result.buckets] == [0, 1, 0]
    assert [b.available_tables for b in result.buckets] == [0, 0, 1]


def test_last_bucket_state_equals_the_snapshot() -> None:
    for as_of in (5_000, 20_000, 26_999, 27_000):
        result = series(TABLE_EVENTS, as_of)
        timeline = resolve_timeline(as_of, run_duration_ms=None, latest_event_ms=None)
        snapshot = project(TABLE_EVENTS, run_id=RUN, timeline=timeline, inventories={})
        last = result.buckets[-1]
        assert last.end_ms == as_of
        assert (last.dirty_tables, last.available_tables, last.active_incidents) == (
            snapshot.counts.dirty,
            snapshot.counts.available,
            snapshot.performance.active_incidents,
        )


def test_series_never_extends_beyond_as_of() -> None:
    result = series([*TABLE_EVENTS, *VISITOR_EVENTS], 12_000, bucket=5_000)

    assert result.buckets[-1].end_ms == 12_000
    assert result.bucket_count == 3
    assert sum(b.exits for b in result.buckets) == 0  # the 25 000 exit is in the future


def test_empty_series_has_one_zero_bucket() -> None:
    result = series([], 0)

    assert result.bucket_count == 1
    assert result.buckets[0].model_dump() == {
        "start_ms": 0,
        "end_ms": 0,
        "end_inclusive": True,
        "entries": 0,
        "exits": 0,
        "cashier_visits": 0,
        "track_lost": 0,
        "occupied_tables": 0,
        "available_tables": 0,
        "dirty_tables": 0,
        "unknown_tables": 0,
        "active_incidents": 0,
    }


@pytest.mark.parametrize("bucket", [5_000, 10_000, 30_000, 60_000, 300_000, 900_000])
def test_every_supported_bucket_size(bucket: int) -> None:
    result = series(VISITOR_EVENTS, 300_000, bucket=bucket)

    assert result.bucket_count == bucket_count(bucket, 300_000)
    assert sum(b.entries for b in result.buckets) == 3


# --- Stage 5B.2: processed-coverage fallback for stream endpoints -----------------------------


def test_stream_only_run_uses_processed_coverage_not_zero() -> None:
    timeline = resolve_timeline(
        None, run_duration_ms=None, latest_event_ms=None, coverage_end_ms=3_600_000
    )

    assert (timeline.as_of_ms, timeline.as_of_source) == (3_600_000, "processed_coverage")
    assert timeline.limitations


def test_verified_duration_wins_over_coverage_and_events() -> None:
    timeline = resolve_timeline(
        None, run_duration_ms=300_033, latest_event_ms=265_700, coverage_end_ms=300_000
    )

    assert (timeline.as_of_ms, timeline.as_of_source) == (300_033, "run_duration")


def test_latest_event_after_coverage_is_kept() -> None:
    timeline = resolve_timeline(
        None, run_duration_ms=None, latest_event_ms=9_000, coverage_end_ms=5_000
    )

    assert timeline.timeline_end_source == "latest_event"


def test_without_coverage_the_5b1_rules_are_unchanged() -> None:
    assert resolve_timeline(
        None, run_duration_ms=None, latest_event_ms=119_000
    ) == resolve_timeline(None, run_duration_ms=None, latest_event_ms=119_000, coverage_end_ms=None)
