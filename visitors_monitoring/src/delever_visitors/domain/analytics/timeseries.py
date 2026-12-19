"""Bucketed time series for charts over [0, as_of_ms].

Bucket boundaries
-----------------
Bucket `i` starts at `i * bucket_ms`. Every bucket is half-open,
`[start_ms, end_ms)`, except the last, which ends at `as_of_ms` and is closed
(`end_inclusive`), so an event exactly at the playhead is counted once. The series
never extends beyond `as_of_ms`, and empty buckets appear only inside that known
interval.

Two kinds of value
------------------
* Event counts (`entries`, `exits`, `cashier_visits`, `track_lost`): events whose
  `ts_ms` falls inside the bucket.
* State values (`occupied_tables`, `available_tables`, `dirty_tables`,
  `unknown_tables`, `active_incidents`): the state at `end_ms` including events at
  `end_ms`, i.e. what a snapshot request with `as_of_ms = end_ms` reports. The last
  bucket's state values therefore equal the overview at `as_of_ms`. An event exactly
  on a boundary is counted in the bucket that starts there but is already part of
  the state at the end of the bucket before it.
"""

from collections.abc import Iterable, Mapping
from typing import Final

from delever_visitors.domain.analytics.inventory import CameraInventory
from delever_visitors.domain.analytics.models import (
    Timeline,
    TimeseriesAnalytics,
    TimeseriesBucket,
)
from delever_visitors.domain.analytics.replay import Replay, scoped_events, scoped_inventories
from delever_visitors.domain.analytics.timeline import TIMELINE_START_MS, check_bucket_ms
from delever_visitors.domain.events import Event

_COUNTED: Final = ("entered", "exited", "cashier_visited", "track_lost")


def build_timeseries(
    events: Iterable[Event],
    *,
    run_id: str,
    timeline: Timeline,
    inventories: Mapping[str, CameraInventory],
    bucket_ms: int,
    camera_id: str | None = None,
) -> TimeseriesAnalytics:
    as_of = timeline.as_of_ms
    count = check_bucket_ms(bucket_ms, as_of)
    ordered = scoped_events(events, as_of_ms=as_of, camera_id=camera_id)

    # Pass 1: event counts per bucket (the last bucket is closed at as_of_ms).
    tallies = [dict.fromkeys(_COUNTED, 0) for _ in range(count)]
    for event in ordered:
        if event.type in _COUNTED:
            index = min((event.ts_ms - TIMELINE_START_MS) // bucket_ms, count - 1)
            tallies[index][event.type] += 1

    # Pass 2: state at each bucket end, including events at that instant.
    replay = Replay(scoped_inventories(inventories, camera_id))
    position = 0
    buckets: list[TimeseriesBucket] = []
    for index in range(count):
        start = TIMELINE_START_MS + index * bucket_ms
        last = index == count - 1
        end = as_of if last else start + bucket_ms
        while position < len(ordered) and ordered[position].ts_ms <= end:
            replay.apply(ordered[position])
            position += 1
        state = replay.state_counts()
        bucket_tally = tallies[index]
        buckets.append(
            TimeseriesBucket(
                start_ms=start,
                end_ms=end,
                end_inclusive=last,
                entries=bucket_tally["entered"],
                exits=bucket_tally["exited"],
                cashier_visits=bucket_tally["cashier_visited"],
                track_lost=bucket_tally["track_lost"],
                occupied_tables=state.occupied,
                available_tables=state.available,
                dirty_tables=state.dirty,
                unknown_tables=state.unknown,
                active_incidents=state.active_incidents,
            )
        )

    return TimeseriesAnalytics(
        run_id=run_id,
        camera_id=camera_id,
        timeline=timeline,
        bucket_ms=bucket_ms,
        bucket_count=len(buckets),
        buckets=buckets,
    )
