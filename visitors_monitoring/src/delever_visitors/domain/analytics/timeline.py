"""Which recording instant an analytics request is evaluated at.

Rules
-----
* With `as_of_ms`: the response uses only events with `ts_ms <= as_of_ms`. If the
  run has a recorded `duration_ms` and the request is later, it is clamped to the
  duration (`as_of_clamped`). Without a duration the requested instant is used as
  given: it is the playhead of the recording being shown.
* Without `as_of_ms`: the end of the known timeline, i.e. the run's `duration_ms`
  when recorded, otherwise the latest stored event in scope (a lower bound of the
  recording length, reported as a limitation). With neither, the timeline is empty
  and the response is evaluated at 0.

The timeline always starts at 0 (the start of the recording). Ingestion time and
the system clock are never used.
"""

from typing import Final

from delever_visitors.core.errors import InvalidQueryError
from delever_visitors.domain.analytics.models import Timeline

TIMELINE_START_MS: Final = 0

ALLOWED_BUCKET_MS: Final[tuple[int, ...]] = (5_000, 10_000, 30_000, 60_000, 300_000, 900_000)
DEFAULT_BUCKET_MS: Final = 10_000
MAX_BUCKETS: Final = 2_000

LIMITATION_NO_DURATION: Final = (
    "The run has no recorded duration_ms; the timeline ends at the latest stored event, "
    "which may be earlier than the end of the recording."
)
LIMITATION_AFTER_LATEST_EVENT: Final = (
    "as_of_ms is after the latest stored event and the run duration is unknown; the "
    "last known states are extended to as_of_ms."
)
LIMITATION_EMPTY: Final = "The scope has no stored events and the run has no duration_ms."
LIMITATION_EVENTS_AFTER_DURATION: Final = (
    "Stored events extend beyond the run's duration_ms; they are ignored without as_of_ms."
)


LIMITATION_COVERAGE: Final = (
    "The run has no recorded duration_ms; the timeline ends at the processed coverage of "
    "the visitor export (its last processed frame), not at a verified recording length."
)


def resolve_timeline(
    requested_as_of_ms: int | None,
    *,
    run_duration_ms: int | None,
    latest_event_ms: int | None,
    coverage_end_ms: int | None = None,
) -> Timeline:
    """Effective evaluation instant for a request (pure; see the module rules).

    `coverage_end_ms` (Stage 5B.2 stream endpoints only) is the processed end of a
    visitor export; without a run duration it bounds the timeline instead of the
    latest event, which may be much earlier for stream-only runs.
    """
    if requested_as_of_ms is not None and (
        isinstance(requested_as_of_ms, bool) or requested_as_of_ms < 0
    ):
        raise InvalidQueryError("as_of_ms must be a non-negative integer number of milliseconds")

    limitations: list[str] = []
    end: int | None
    if run_duration_ms is not None:
        end, end_source = run_duration_ms, "run_duration"
        if latest_event_ms is not None and latest_event_ms > run_duration_ms:
            limitations.append(LIMITATION_EVENTS_AFTER_DURATION)
    elif coverage_end_ms is not None and (
        latest_event_ms is None or coverage_end_ms >= latest_event_ms
    ):
        end, end_source = coverage_end_ms, "processed_coverage"
        limitations.append(LIMITATION_COVERAGE)
    elif latest_event_ms is not None:
        end, end_source = latest_event_ms, "latest_event"
        limitations.append(LIMITATION_NO_DURATION)
    else:
        end, end_source = None, "none"

    clamped = False
    if requested_as_of_ms is not None:
        as_of = requested_as_of_ms
        as_of_source = "requested"
        if end_source == "run_duration" and end is not None and as_of > end:
            as_of, clamped = end, True
        elif (
            end_source in ("latest_event", "processed_coverage") and end is not None and as_of > end
        ):
            limitations.append(LIMITATION_AFTER_LATEST_EVENT)
    elif end is not None:
        as_of, as_of_source = end, end_source
    else:
        as_of, as_of_source = TIMELINE_START_MS, "none"
        limitations.append(LIMITATION_EMPTY)

    return Timeline.model_validate(
        {
            "requested_as_of_ms": requested_as_of_ms,
            "as_of_ms": as_of,
            "as_of_source": as_of_source,
            "as_of_clamped": clamped,
            "timeline_start_ms": TIMELINE_START_MS,
            "timeline_end_ms": end,
            "timeline_end_source": end_source,
            "limitations": limitations,
        }
    )


def check_bucket_ms(bucket_ms: int, as_of_ms: int) -> int:
    """Validate a time-series bucket size and return the number of buckets."""
    if isinstance(bucket_ms, bool) or bucket_ms not in ALLOWED_BUCKET_MS:
        allowed = ", ".join(str(value) for value in ALLOWED_BUCKET_MS)
        raise InvalidQueryError(f"bucket_ms must be one of: {allowed}")
    count = bucket_count(bucket_ms, as_of_ms)
    if count > MAX_BUCKETS:
        raise InvalidQueryError(
            f"{count} buckets requested; at most {MAX_BUCKETS} are allowed, use a larger bucket_ms"
        )
    return count


def bucket_count(bucket_ms: int, as_of_ms: int) -> int:
    """Buckets covering [0, as_of_ms]: ceil(as_of_ms / bucket_ms), at least one."""
    span = as_of_ms - TIMELINE_START_MS
    return max(1, -(-span // bucket_ms))
