"""Versioned analytical output records of the visitor-event engine (schema 1.0).

These records are *not* part of the backend's event union
(`domain.events.Event`) and are not accepted by ingestion today. Only
`entered`, `exited`, `cashier_visited` and `track_lost` are written as
existing domain events (`events.jsonl`). Everything here is written to
separate JSONL files for the analytics stage; see docs/visitor_events.md.

Time fields are run-timeline milliseconds of the tracking records.
"""

from typing import Annotated, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, Strict

from delever_visitors.domain.primitives import (
    DurationMs,
    Identifier,
    NormalizedCoordinate,
    TimestampMs,
)

RECORD_SCHEMA_VERSION: Final = "1.0"

Count = Annotated[int, Strict(), Field(ge=0)]
Ratio = Annotated[float, Field(ge=0.0, le=1.0, allow_inf_nan=False)]

CrossingDirection = Literal["entry", "exit"]
CrossingStatus = Literal["confirmed", "uncertain"]
SessionOrigin = Literal["present_at_start", "confirmed_entry", "uncertain_entry", "appeared"]
SessionEnd = Literal[
    "confirmed_exit",
    "uncertain_exit",
    "track_lost",
    "recording_ended",
    "reentered",  # a new confirmed entry by the same track started a new session
]
ZoneEndReason = Literal[
    "left_zone", "unobserved", "session_exit", "track_lost", "recording_ended", "session_closed"
]
QueueStatus = Literal["candidate", "waiting"]
QueueOutcome = Literal["reached_service", "left_queue_area", "unknown"]
VisitOutcome = Literal[
    "counter_interaction_observed", "no_counter_interaction_observed", "not_assessable"
]
Observability = Literal["sufficient", "insufficient"]


class _Record(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: Literal["1.0"] = RECORD_SCHEMA_VERSION
    run_id: Identifier
    camera_id: Identifier


class GateCrossingRecord(_Record):
    """One entry/exit decision at a gate, confirmed or uncertain.

    Uncertain candidates (`status="uncertain"`) are never counted. `counted`
    is true only for confirmed crossings of a counting gate; those also have
    an `event_id` in events.jsonl.
    """

    record_type: Literal["gate_crossing"] = "gate_crossing"
    track_id: Identifier
    session_id: Identifier | None
    gate_id: Identifier
    direction: CrossingDirection
    status: CrossingStatus
    counted: bool
    # Time of the first observation past the first line of the sequence
    # (the threshold for entries, the interior line for exits).
    ts_ms: TimestampMs
    # Time the decision was made (second line crossed, or track/recording end).
    decided_ts_ms: TimestampMs
    reason: str | None = None
    event_id: Identifier | None = None


class ZoneVisitRef(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    zone_id: Identifier
    kind: str
    start_ts_ms: TimestampMs
    end_ts_ms: TimestampMs | None


class SessionRecord(_Record):
    """One observed visitor session (one tracker identity; never merged across tracks)."""

    record_type: Literal["visitor_session"] = "visitor_session"
    session_id: Identifier
    track_id: Identifier
    origin: SessionOrigin
    end: SessionEnd
    first_observed_ts_ms: TimestampMs
    last_observed_ts_ms: TimestampMs
    observed_duration_ms: DurationMs
    entry_ts_ms: TimestampMs | None
    entry_gate_id: Identifier | None
    entry_counted: bool
    exit_ts_ms: TimestampMs | None
    exit_gate_id: Identifier | None
    exit_counted: bool
    # Confirmed entry and exit at counting gates.
    complete: bool
    # exit - entry, only for complete visits.
    visit_duration_ms: DurationMs | None
    counter_interaction: bool
    queue_interaction: QueueStatus | None
    coffee_interaction: bool
    seating_interaction: bool
    zone_history: tuple[ZoneVisitRef, ...]
    journey: str
    reliable_coverage: Ratio
    max_reliable_gap_ms: DurationMs
    observability: Observability
    visit_outcome: VisitOutcome | None
    # Complete, sufficiently observed, no counter interaction observed and no
    # unresolved gap. Not proof that no purchase happened.
    potentially_unserved: bool
    uncertainty_reasons: tuple[str, ...]


class ZoneInteractionRecord(_Record):
    """One stabilised, qualifying stay of a session in a zone."""

    record_type: Literal["zone_interaction"] = "zone_interaction"
    interaction_id: Identifier
    session_id: Identifier
    track_id: Identifier
    zone_id: Identifier
    kind: str
    start_ts_ms: TimestampMs
    end_ts_ms: TimestampMs
    dwell_ms: DurationMs
    # Ended by observably leaving the zone (not by a gap, loss or recording end).
    complete: bool
    end_reason: ZoneEndReason
    observed_samples: Count
    unreliable_samples: Count
    max_gap_ms: DurationMs
    quality: Literal["good", "degraded"]
    queue_status: QueueStatus | None = None
    queue_outcome: QueueOutcome | None = None
    slow_ms: DurationMs | None = None
    # Decrease of the distance to the counter reference point (normalised
    # units, positive = moved toward the counter); null without a counter zone.
    progress_toward_counter: float | None = None


class SpatialObservation(_Record):
    """Reliable floor positions of one track aggregated over one time bin."""

    record_type: Literal["spatial_observation"] = "spatial_observation"
    track_id: Identifier
    session_id: Identifier | None
    bin_start_ts_ms: TimestampMs
    bin_end_ts_ms: TimestampMs
    x: NormalizedCoordinate
    y: NormalizedCoordinate
    # Recording time represented by these positions (capped per observation).
    weight_ms: DurationMs
    samples: Annotated[int, Strict(), Field(ge=1)]
    zones: tuple[Identifier, ...]
    reliability: Literal["reliable"] = "reliable"


class QueueSample(_Record):
    record_type: Literal["queue_sample"] = "queue_sample"
    zone_id: Identifier
    ts_ms: TimestampMs
    # Sessions currently in the queue area (stabilised presence).
    candidates: Count
    # Of those, confirmed waiting under the configured heuristic.
    waiting: Count
