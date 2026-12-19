"""Consumer models of Stage 4B's analytical visitor records (schema 1.0).

Mirrors `vision/visitor_events/records.py` (owned by the vision stage), because the
backend must not import `vision/`. Unknown fields are rejected so contract drift
surfaces at import time. Only the four streams the backend persists are modelled:
`sessions.jsonl`, `zone_interactions.jsonl`, `queue_samples.jsonl` and
`spatial_observations.jsonl`. `crossings.jsonl` and `associations.jsonl` are read
by nobody here (crossings are already summarised by the operational events).

Semantics (docs/visitor_events.md): sessions and stays are tracker identities, not
people; a counter interaction is not a purchase; `track_lost` is not an exit.
"""

from typing import Annotated, Final, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, Strict, model_validator

from delever_visitors.domain.primitives import (
    DurationMs,
    Identifier,
    NormalizedCoordinate,
    TimestampMs,
)

RECORD_SCHEMA_VERSION: Final = "1.0"

Count = Annotated[int, Strict(), Field(ge=0)]
Ratio = Annotated[float, Field(ge=0.0, le=1.0, allow_inf_nan=False)]
QueueStatus = Literal["candidate", "waiting"]
QueueOutcome = Literal["reached_service", "left_queue_area", "unknown"]


class _Record(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: Literal["1.0"]
    run_id: Identifier
    camera_id: Identifier


class ZoneVisitRef(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    zone_id: Identifier
    kind: str
    start_ts_ms: TimestampMs
    end_ts_ms: TimestampMs | None


class VisitorSession(_Record):
    record_type: Literal["visitor_session"]
    session_id: Identifier
    track_id: Identifier
    origin: Literal["present_at_start", "confirmed_entry", "uncertain_entry", "appeared"]
    end: Literal["confirmed_exit", "uncertain_exit", "track_lost", "recording_ended", "reentered"]
    first_observed_ts_ms: TimestampMs
    last_observed_ts_ms: TimestampMs
    observed_duration_ms: DurationMs
    entry_ts_ms: TimestampMs | None
    entry_gate_id: Identifier | None
    entry_counted: bool
    exit_ts_ms: TimestampMs | None
    exit_gate_id: Identifier | None
    exit_counted: bool
    complete: bool
    visit_duration_ms: DurationMs | None
    counter_interaction: bool
    queue_interaction: QueueStatus | None
    coffee_interaction: bool
    seating_interaction: bool
    zone_history: tuple[ZoneVisitRef, ...]
    journey: str
    reliable_coverage: Ratio
    max_reliable_gap_ms: DurationMs
    observability: Literal["sufficient", "insufficient"]
    visit_outcome: (
        Literal["counter_interaction_observed", "no_counter_interaction_observed", "not_assessable"]
        | None
    )
    potentially_unserved: bool
    uncertainty_reasons: tuple[str, ...]

    @model_validator(mode="after")
    def check_times(self) -> Self:
        if self.last_observed_ts_ms < self.first_observed_ts_ms:
            raise ValueError("last_observed_ts_ms precedes first_observed_ts_ms")
        if self.complete and (self.entry_ts_ms is None or self.exit_ts_ms is None):
            raise ValueError("a complete session needs entry_ts_ms and exit_ts_ms")
        if self.visit_duration_ms is not None and not self.complete:
            raise ValueError("visit_duration_ms is only defined for complete sessions")
        return self


class ZoneStay(_Record):
    record_type: Literal["zone_interaction"]
    interaction_id: Identifier
    session_id: Identifier
    track_id: Identifier
    zone_id: Identifier
    kind: str
    start_ts_ms: TimestampMs
    end_ts_ms: TimestampMs
    dwell_ms: DurationMs
    complete: bool
    end_reason: Literal[
        "left_zone", "unobserved", "session_exit", "track_lost", "recording_ended", "session_closed"
    ]
    observed_samples: Count
    unreliable_samples: Count
    max_gap_ms: DurationMs
    quality: Literal["good", "degraded"]
    queue_status: QueueStatus | None = None
    queue_outcome: QueueOutcome | None = None
    slow_ms: DurationMs | None = None
    progress_toward_counter: float | None = None

    @model_validator(mode="after")
    def check_times(self) -> Self:
        if self.end_ts_ms < self.start_ts_ms:
            raise ValueError("end_ts_ms precedes start_ts_ms")
        return self


class SpatialBin(_Record):
    """Reliable floor positions of one track in one time bin.

    `weight_ms` sums, per observation, the time since the track's previous reliable
    observation (capped at the producer's `max_weight_ms`), so a bin's first
    observation can carry time from just before `bin_start_ts_ms`. The bound
    `weight_ms <= bin length + max_weight_ms` is checked at import time.
    """

    record_type: Literal["spatial_observation"]
    track_id: Identifier
    session_id: Identifier | None
    bin_start_ts_ms: TimestampMs
    bin_end_ts_ms: TimestampMs
    x: NormalizedCoordinate
    y: NormalizedCoordinate
    weight_ms: DurationMs
    samples: Annotated[int, Strict(), Field(ge=1)]
    zones: tuple[Identifier, ...]
    reliability: Literal["reliable"]

    @model_validator(mode="after")
    def check_bin(self) -> Self:
        if self.bin_end_ts_ms <= self.bin_start_ts_ms:
            raise ValueError("bin_end_ts_ms must be after bin_start_ts_ms")
        return self


class QueueSample(_Record):
    record_type: Literal["queue_sample"]
    zone_id: Identifier
    ts_ms: TimestampMs
    candidates: Count
    waiting: Count

    @model_validator(mode="after")
    def check_counts(self) -> Self:
        if self.waiting > self.candidates:
            raise ValueError("waiting cannot exceed candidates")
        return self


VisitorRecord = VisitorSession | ZoneStay | SpatialBin | QueueSample

STREAM_MODELS: Final[dict[str, type[VisitorRecord]]] = {
    "sessions": VisitorSession,
    "zone_interactions": ZoneStay,
    "queue_samples": QueueSample,
    "spatial_observations": SpatialBin,
}
STREAM_FILES: Final[dict[str, str]] = {name: f"{name}.jsonl" for name in STREAM_MODELS}


def record_key(stream: str, record: VisitorRecord) -> tuple[str | int, ...]:
    """Stable source key of a record within (run_id, camera_id)."""
    match record:
        case VisitorSession():
            return (record.session_id,)
        case ZoneStay():
            return (record.interaction_id,)
        case QueueSample():
            return (record.zone_id, record.ts_ms)
        case SpatialBin():
            return (record.track_id, record.bin_start_ts_ms, record.session_id or "")
    raise ValueError(f"unknown stream {stream!r}")
