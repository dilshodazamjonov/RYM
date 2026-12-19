"""Queue, zone, journey and heatmap analytics from Stage 4B streams at a replay instant.

Pure functions over validated records (no database). Every metric is evaluated at
`as_of_ms` with only what was knowable then:

* **Zone stays** count from their *qualification* instant, `start + min_dwell_ms`
  (the producer writes a stay only once it qualifies), and their dwell is clipped
  to `as_of_ms`. A stay is *completed* only once its end is decided
  (`end_ts_ms + exit_ms <= as_of_ms`).
* **Sessions** are tracker identities, never customers. An end reason is counted
  only after the producer could decide it (track loss: last observation +
  `track_retention_ms`; exits: exit + `max_completion_ms`; recording end: the end
  of the processed coverage). Journeys complete only when a confirmed exit at a
  counting gate is decided.
* **Queue samples** are piecewise constant for `sample_interval_ms`. Time without a
  sample (a gap) is uncovered: it is never counted as an empty queue.

Thresholds come from the export's own effective configuration (stored provenance);
when one is missing the dependent metric is unavailable instead of guessed.
"""

import statistics
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field

from delever_visitors.domain.analytics.models import DurationStats, Timeline, UnavailableMetric
from delever_visitors.domain.analytics.timeline import check_bucket_ms
from delever_visitors.domain.visitor_records import VisitorSession, ZoneStay


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


def _stats(values: Sequence[int]) -> DurationStats:
    if not values:
        return DurationStats(count=0, mean_ms=None, median_ms=None, min_ms=None, max_ms=None)
    return DurationStats(
        count=len(values),
        mean_ms=round(statistics.fmean(values), 1),
        median_ms=round(float(statistics.median(values)), 1),
        min_ms=min(values),
        max_ms=max(values),
    )


def _get(mapping: Any, *keys: str) -> Any:
    for key in keys:
        if not isinstance(mapping, Mapping):
            return None
        mapping = mapping.get(key)
    return mapping


@dataclass(frozen=True, slots=True)
class StreamContext:
    """Thresholds and coverage of one camera's export (from stored provenance)."""

    provenance: Mapping[str, Any]

    def threshold(self, *keys: str) -> int | None:
        value = _get(self.provenance, "thresholds", *keys)
        return value if isinstance(value, int) and not isinstance(value, bool) else None

    @property
    def coverage_start_ms(self) -> int | None:
        value = _get(self.provenance, "processing", "first_ts_ms")
        return value if isinstance(value, int) else None

    @property
    def coverage_end_ms(self) -> int | None:
        value = _get(self.provenance, "processing", "last_ts_ms")
        return value if isinstance(value, int) else None

    def min_dwell_ms(self, zone_id: str) -> int | None:
        for zone in self.provenance.get("zones") or []:
            if isinstance(zone, Mapping) and zone.get("zone_id") == zone_id:
                specific = zone.get("min_dwell_ms")
                if isinstance(specific, int):
                    return specific
        return self.threshold("zones", "min_dwell_ms")

    def stay_decided_at(self, stay: ZoneStay) -> int | None:
        """When the producer could know that `stay` had ended (None: threshold unknown)."""
        delays = {
            "left_zone": self.threshold("zones", "exit_ms"),
            "unobserved": self.threshold("zones", "max_gap_ms"),
            "track_lost": self.threshold("sessions", "track_retention_ms"),
            "session_exit": self.threshold("crossing", "max_completion_ms"),
        }
        if stay.end_reason in {"recording_ended", "session_closed"}:
            return self.coverage_end_ms
        delay = delays.get(stay.end_reason)
        return None if delay is None else stay.end_ts_ms + delay

    def outcome_decided_at(self, stay: ZoneStay) -> int | None:
        """Queue outcome: the stay's end is decided and the service link window has passed."""
        decided = self.stay_decided_at(stay)
        if stay.end_reason in {"recording_ended", "session_closed"}:
            return decided
        link = self.threshold("queue", "service_link_ms")
        if decided is None or link is None:
            return None
        return max(decided, stay.end_ts_ms + link)

    def observed_end(self, as_of_ms: int) -> int:
        end = self.coverage_end_ms
        return as_of_ms if end is None else min(as_of_ms, end)


class StreamAvailability(_Model):
    stream: str
    available: bool
    record_count: int | None
    source_name: str | None
    reason: str | None


class StreamCoverage(_Model):
    processed_start_ms: int | None = Field(description="First processed ts_ms of the export.")
    processed_end_ms: int | None = Field(description="Last processed ts_ms of the export.")
    observed_until_ms: int = Field(description="min(as_of_ms, processed_end_ms).")
    config: str | None = Field(description="Producer configuration (relative path).")
    config_status: str | None
    export_run_id: str | None


# --- Queue ------------------------------------------------------------------------------


class QueueBucket(_Model):
    start_ms: int
    end_ms: int
    covered_ms: int = Field(description="Time inside the bucket covered by queue samples.")
    mean_waiting: float | None = Field(description="Time-weighted mean; null without coverage.")
    max_waiting: int | None
    mean_candidates: float | None


class WaitExclusions(_Model):
    in_progress: int = Field(description="Waiting stays not ended at as_of_ms.")
    ended_without_leaving: int = Field(
        description="Ended by track loss, a gap or the recording end (end not observed)."
    )
    started_at_recording_start: int = Field(
        description="Began at the first processed instant: true start unobserved."
    )


class QueueZoneMetrics(_Model):
    zone_id: str
    current_waiting: int | None = Field(
        description="Confirmed waiting at as_of_ms; null when no sample covers as_of_ms."
    )
    current_candidates: int | None
    current_reason: str | None
    peak_waiting: int | None
    peak_waiting_at_ms: int | None
    mean_waiting: float | None = Field(description="Time-weighted over covered time only.")
    covered_ms: int
    coverage_pct: float | None = Field(description="covered_ms / observed span * 100.")
    gap_ms: int = Field(description="Observed span not covered by samples (not counted as 0).")
    closing_samples_ignored: int = Field(
        description="Extra samples at an already sampled instant (end-of-recording closure)."
    )
    completed_waits: DurationStats = Field(
        description="Dwell of confirmed-waiting stays that observably left the queue area."
    )
    wait_exclusions: WaitExclusions
    outcomes: dict[str, int] = Field(
        description="Decided queue-stay outcomes (end + service_link_ms <= as_of_ms)."
    )
    queue_to_counter_transitions: int = Field(
        description="Decided queue stays with outcome reached_service (not purchases)."
    )
    buckets: list[QueueBucket]


class QueueAnalytics(_Model):
    run_id: str
    camera_id: str
    timeline: Timeline
    coverage: StreamCoverage
    sample_interval_ms: int | None
    bucket_ms: int
    zones: list[QueueZoneMetrics]
    availability: list[StreamAvailability]
    unavailable_metrics: list[UnavailableMetric]
    notes: list[str]


QueueRow = tuple[str, int, int, int, int]  # zone_id, ts_ms, seq, candidates, waiting

QUEUE_NOTES: Final = (
    "waiting = confirmed waiting under the producer's heuristic (slow presence linked to "
    "the counter); candidates = stabilised presence in the queue polygon.",
    "Time without a queue sample is a gap and is excluded from means; it is never zero.",
    "A wait that began at the first processed instant has an unobserved start and is "
    "excluded from completed-wait durations.",
)


def build_queue(
    *,
    run_id: str,
    camera_id: str,
    timeline: Timeline,
    context: StreamContext,
    samples: Sequence[QueueRow],
    stays: Sequence[ZoneStay],
    bucket_ms: int,
    availability: list[StreamAvailability],
    coverage: StreamCoverage,
) -> QueueAnalytics:
    as_of = timeline.as_of_ms
    end = context.observed_end(as_of)
    start = context.coverage_start_ms or 0
    interval = context.threshold("queue", "sample_interval_ms")
    service_link = context.threshold("queue", "service_link_ms")
    unavailable: list[UnavailableMetric] = []
    zones: list[QueueZoneMetrics] = []

    if interval is None and samples:
        unavailable.append(
            UnavailableMetric(
                metric="queue_length",
                reason="The export does not state its queue sample interval.",
            )
        )

    zone_ids = sorted({row[0] for row in samples} | {s.zone_id for s in stays if s.kind == "queue"})
    for zone_id in zone_ids:
        rows = [row for row in samples if row[0] == zone_id and row[1] <= as_of]
        observed = [row for row in rows if row[2] == 0]
        closing = len(rows) - len(observed)
        segments: list[tuple[int, int, int, int]] = []  # (from, to, waiting, candidates)
        if interval is not None:
            for index, row in enumerate(observed):
                seg_start = row[1]
                nxt = observed[index + 1][1] if index + 1 < len(observed) else None
                seg_end = min(seg_start + interval, end, nxt if nxt is not None else end)
                if seg_end > seg_start:
                    segments.append((seg_start, seg_end, row[4], row[3]))
        covered = sum(b - a for a, b, _, _ in segments)
        span = max(0, end - start)

        current: tuple[int, int] | None = None
        reason: str | None = None
        latest = observed[-1] if observed else None
        if interval is None:
            reason = "sample interval unknown"
        elif latest is None:
            reason = "no queue sample at or before as_of_ms"
        elif context.coverage_end_ms is not None and as_of > context.coverage_end_ms:
            reason = "as_of_ms is after the processed coverage"
        elif as_of - latest[1] >= interval:
            reason = "no sample within one interval of as_of_ms (gap)"
        else:
            current = (latest[4], latest[3])

        peak = max(observed, key=lambda r: (r[4], -r[1]), default=None)
        buckets: list[QueueBucket] = []
        if interval is not None:
            count = check_bucket_ms(bucket_ms, as_of)
            for index in range(count):
                bucket_start = index * bucket_ms
                bucket_end = as_of if index == count - 1 else bucket_start + bucket_ms
                parts = [
                    (max(a, bucket_start), min(b, bucket_end), w, c)
                    for a, b, w, c in segments
                    if b > bucket_start and a < bucket_end
                ]
                cov = sum(b - a for a, b, _, _ in parts)
                buckets.append(
                    QueueBucket(
                        start_ms=bucket_start,
                        end_ms=bucket_end,
                        covered_ms=cov,
                        mean_waiting=(
                            round(sum((b - a) * w for a, b, w, _ in parts) / cov, 3)
                            if cov
                            else None
                        ),
                        max_waiting=max((w for _, _, w, _ in parts), default=None),
                        mean_candidates=(
                            round(sum((b - a) * c for a, b, _, c in parts) / cov, 3)
                            if cov
                            else None
                        ),
                    )
                )

        queue_stays = [s for s in stays if s.zone_id == zone_id and s.kind == "queue"]
        waits_done: list[int] = []
        in_progress = ended_open = left_censored = 0
        for stay in queue_stays:
            if stay.queue_status != "waiting":
                continue
            decided_at = context.stay_decided_at(stay)
            if stay.end_ts_ms > as_of or decided_at is None or decided_at > as_of:
                in_progress += 1
            elif not stay.complete:
                ended_open += 1
            elif start is not None and stay.start_ts_ms <= start:
                left_censored += 1
            else:
                waits_done.append(stay.dwell_ms)
        outcomes: dict[str, int] = {}
        transitions = 0
        if service_link is not None:
            for stay in queue_stays:
                outcome_at = context.outcome_decided_at(stay)
                if stay.queue_outcome is None or outcome_at is None or outcome_at > as_of:
                    continue
                key = f"{stay.queue_status}:{stay.queue_outcome}"
                outcomes[key] = outcomes.get(key, 0) + 1
                transitions += stay.queue_outcome == "reached_service"

        zones.append(
            QueueZoneMetrics(
                zone_id=zone_id,
                current_waiting=current[0] if current else None,
                current_candidates=current[1] if current else None,
                current_reason=reason,
                peak_waiting=peak[4] if peak else None,
                peak_waiting_at_ms=peak[1] if peak else None,
                mean_waiting=(
                    round(sum((b - a) * w for a, b, w, _ in segments) / covered, 3)
                    if covered
                    else None
                ),
                covered_ms=covered,
                coverage_pct=round(covered * 100 / span, 2) if span else None,
                gap_ms=max(0, span - covered),
                closing_samples_ignored=closing,
                completed_waits=_stats(waits_done),
                wait_exclusions=WaitExclusions(
                    in_progress=in_progress,
                    ended_without_leaving=ended_open,
                    started_at_recording_start=left_censored,
                ),
                outcomes=dict(sorted(outcomes.items())),
                queue_to_counter_transitions=transitions,
                buckets=buckets,
            )
        )
    if service_link is None and stays:
        unavailable.append(
            UnavailableMetric(
                metric="queue_outcomes", reason="The export does not state service_link_ms."
            )
        )
    unavailable.append(
        UnavailableMetric(
            metric="queue_abandonment",
            reason="left_queue_area means the person left the queue polygon, not the venue; "
            "abandonment is not established by the export.",
        )
    )
    return QueueAnalytics(
        run_id=run_id,
        camera_id=camera_id,
        timeline=timeline,
        coverage=coverage,
        sample_interval_ms=interval,
        bucket_ms=bucket_ms,
        zones=zones,
        availability=availability,
        unavailable_metrics=unavailable,
        notes=list(QUEUE_NOTES),
    )


# --- Zones and journeys -------------------------------------------------------------------


class ZoneMetrics(_Model):
    zone_id: str
    kind: str
    qualified_stays: int = Field(description="Stays qualified at or before as_of_ms.")
    active_stays: int = Field(description="Qualified stays still in the zone at as_of_ms.")
    tracker_identities: int = Field(description="Distinct track_ids (not people).")
    dwell_ms_total: int = Field(description="Dwell clipped to as_of_ms.")
    completed_stays: DurationStats = Field(
        description="Stays that observably left the zone, decided by as_of_ms."
    )


class JourneyMetrics(_Model):
    sessions_started: int = Field(description="Tracker sessions first observed by as_of_ms.")
    sessions_active: int = Field(description="Sessions still observed at as_of_ms.")
    sessions_ended_by_reason: dict[str, int] = Field(
        description="End reasons the producer could decide by as_of_ms."
    )
    sessions_end_undecided: int
    origins: dict[str, int] = Field(
        description="Origins established by as_of_ms (entries only after their entry)."
    )
    completed_journeys: int = Field(
        description="Confirmed entry and exit at counting gates, exit decided by as_of_ms."
    )
    incomplete_sessions: int = Field(description="sessions_started - completed_journeys.")
    completed_journey_duration: DurationStats
    assessable_completed_journeys: int = Field(
        description="Completed journeys with sufficient observation."
    )
    with_counter_interaction: int
    without_counter_interaction: int
    counter_interaction_rate: float | None = Field(
        description="with / assessable; null when there is no assessable journey."
    )
    counter_interaction_rate_reason: str | None


class JourneysAnalytics(_Model):
    run_id: str
    camera_id: str
    timeline: Timeline
    coverage: StreamCoverage
    counter_interactions: int = Field(
        description="Qualified counter stays by as_of_ms (observed contact, not purchases)."
    )
    counter_tracker_identities: int
    journeys: JourneyMetrics | None
    zones: list[ZoneMetrics]
    journey_patterns: dict[str, int] | None = Field(
        description="Final journey strings; only at or after the end of the processed coverage."
    )
    availability: list[StreamAvailability]
    unavailable_metrics: list[UnavailableMetric]
    notes: list[str]


JOURNEY_NOTES: Final = (
    "Sessions and journeys are tracker identities, never unique customers.",
    "track_lost is not an exit; a counter interaction is not a purchase.",
    "Entries minus exits is not occupancy.",
    "Stays count from qualification (start + min_dwell_ms); dwell is clipped to as_of_ms.",
    "An end, outcome or completion counts only once the producer could decide it "
    "(its exit hold, gap limit, track retention or the end of the processed coverage).",
)


def _session_decided_at(session: VisitorSession, context: StreamContext) -> int | None:
    retention = context.threshold("sessions", "track_retention_ms")
    completion = context.threshold("crossing", "max_completion_ms")
    match session.end:
        case "confirmed_exit" | "uncertain_exit":
            base = (
                session.exit_ts_ms
                if session.exit_ts_ms is not None
                else session.last_observed_ts_ms
            )
            return None if completion is None else base + completion
        case "track_lost" | "reentered":
            return None if retention is None else session.last_observed_ts_ms + retention
        case "recording_ended":
            return context.coverage_end_ms


def build_journeys(
    *,
    run_id: str,
    camera_id: str,
    timeline: Timeline,
    context: StreamContext,
    sessions: Sequence[VisitorSession] | None,
    stays: Sequence[ZoneStay] | None,
    availability: list[StreamAvailability],
    coverage: StreamCoverage,
) -> JourneysAnalytics:
    as_of = timeline.as_of_ms
    unavailable: list[UnavailableMetric] = []

    zones: list[ZoneMetrics] = []
    counter_stays = 0
    counter_tracks: set[str] = set()
    if stays is None:
        unavailable.append(
            UnavailableMetric(metric="zone_dwell", reason="zone_interactions.jsonl not imported")
        )
    else:
        grouped: dict[tuple[str, str], list[ZoneStay]] = {}
        for stay in stays:
            min_dwell = context.min_dwell_ms(stay.zone_id)
            if min_dwell is None or stay.start_ts_ms + min(min_dwell, stay.dwell_ms) > as_of:
                continue
            grouped.setdefault((stay.zone_id, stay.kind), []).append(stay)
        for (zone_id, kind), items in sorted(grouped.items()):
            completed_dwell = [
                s.dwell_ms
                for s in items
                if s.complete and (context.stay_decided_at(s) or as_of + 1) <= as_of
            ]
            zones.append(
                ZoneMetrics(
                    zone_id=zone_id,
                    kind=kind,
                    qualified_stays=len(items),
                    active_stays=sum(s.end_ts_ms > as_of for s in items),
                    tracker_identities=len({s.track_id for s in items}),
                    dwell_ms_total=sum(min(s.end_ts_ms, as_of) - s.start_ts_ms for s in items),
                    completed_stays=_stats(completed_dwell),
                )
            )
            if kind == "counter":
                counter_stays += len(items)
                counter_tracks.update(s.track_id for s in items)

    journeys: JourneyMetrics | None = None
    if sessions is None:
        unavailable.append(
            UnavailableMetric(metric="journeys", reason="sessions.jsonl not imported")
        )
    else:
        started = [s for s in sessions if s.first_observed_ts_ms <= as_of]
        ended: dict[str, int] = {}
        undecided = 0
        origins: dict[str, int] = {}
        completed_sessions: list[VisitorSession] = []
        for session in started:
            decided = _session_decided_at(session, context)
            active = session.last_observed_ts_ms >= as_of
            if not active:
                if decided is not None and decided <= as_of:
                    ended[session.end] = ended.get(session.end, 0) + 1
                    if session.complete and session.end == "confirmed_exit":
                        completed_sessions.append(session)
                else:
                    undecided += 1
            origin: str = session.origin
            if origin in {"confirmed_entry", "uncertain_entry"} and (
                session.entry_ts_ms is not None and session.entry_ts_ms > as_of
            ):
                origin = "not_yet_established"
            origins[origin] = origins.get(origin, 0) + 1
        completed = completed_sessions
        assessable = [s for s in completed if s.observability == "sufficient"]
        with_counter = sum(s.counter_interaction for s in assessable)
        journeys = JourneyMetrics(
            sessions_started=len(started),
            sessions_active=sum(s.last_observed_ts_ms >= as_of for s in started),
            sessions_ended_by_reason=dict(sorted(ended.items())),
            sessions_end_undecided=undecided,
            origins=dict(sorted(origins.items())),
            completed_journeys=len(completed),
            incomplete_sessions=len(started) - len(completed),
            completed_journey_duration=_stats(
                [s.visit_duration_ms for s in completed if s.visit_duration_ms is not None]
            ),
            assessable_completed_journeys=len(assessable),
            with_counter_interaction=with_counter,
            without_counter_interaction=len(assessable) - with_counter,
            counter_interaction_rate=(
                round(with_counter / len(assessable), 4) if assessable else None
            ),
            counter_interaction_rate_reason=(
                None
                if assessable
                else "No completed, sufficiently observed journey (confirmed entry and exit "
                "at counting gates) by as_of_ms."
            ),
        )

    patterns: dict[str, int] | None = None
    end = context.coverage_end_ms
    if sessions is not None and end is not None and as_of >= end:
        patterns = {}
        for session in sessions:
            patterns[session.journey] = patterns.get(session.journey, 0) + 1
        patterns = dict(sorted(patterns.items(), key=lambda item: (-item[1], item[0]))[:50])
    elif sessions is not None:
        unavailable.append(
            UnavailableMetric(
                metric="journey_patterns",
                reason="Journey strings are final summaries; available only at the end of the "
                "processed coverage.",
            )
        )
    return JourneysAnalytics(
        run_id=run_id,
        camera_id=camera_id,
        timeline=timeline,
        coverage=coverage,
        counter_interactions=counter_stays,
        counter_tracker_identities=len(counter_tracks),
        journeys=journeys,
        zones=zones,
        journey_patterns=patterns,
        availability=availability,
        unavailable_metrics=unavailable,
        notes=list(JOURNEY_NOTES),
    )


# --- Heatmap ------------------------------------------------------------------------------

MIN_GRID: Final = 4
MAX_GRID: Final = 96


class HeatmapGrid(_Model):
    width: int
    height: int
    origin: Literal["top_left"] = "top_left"
    x_axis: Literal["left_to_right"] = "left_to_right"
    y_axis: Literal["top_to_bottom"] = "top_to_bottom"
    coordinate_space: Literal["normalized_image"] = "normalized_image"
    cell_rule: str = (
        "col = min(floor(x * width), width - 1), row = min(floor(y * height), height - 1); "
        "x and y are the producer's mean bottom-centre floor point of the bin in [0, 1]"
    )


class HeatmapAnalytics(_Model):
    run_id: str
    camera_id: str
    timeline: Timeline
    coverage: StreamCoverage
    grid: HeatmapGrid
    window_from_ms: int
    included_until_ms: int = Field(
        description="Bins ending at or before this instant are included (<= as_of_ms)."
    )
    unit: Literal["person_seconds"] = "person_seconds"
    cells: list[list[float]] | None = Field(
        description="cells[row][col] person-seconds; null when spatial data is unavailable."
    )
    total_person_seconds: float | None
    max_cell_person_seconds: float | None
    bins_included: int
    zone_located_person_seconds: dict[str, float] | None = Field(
        default=None,
        description="Stage 7: person-seconds of the included bins per producer zone tag (a "
        "bin in several zones counts in each). Compare with zone stay dwell: the difference "
        "is time in the zone without a reliable floor position (e.g. clipped at the frame "
        "edge). Null when spatial data is unavailable.",
    )
    mass_check: dict[str, Any] = Field(
        description="Grid total vs an independent sum of eligible bin weights (must match)."
    )
    filters: list[str]
    availability: list[StreamAvailability]
    unavailable_metrics: list[UnavailableMetric]


HEATMAP_FILTERS: Final = (
    "Only reliable observed floor points (the producer drops predicted, clipped, occluded "
    "and unstable positions).",
    "weight_ms is 0 after a gap above max_gap_ms: no dwell accumulates through gaps.",
    "A bin is included only when it ends at or before as_of_ms (up to one bin of lag, "
    "never future data).",
    "Repeated rows are impossible: bins are keyed by (track_id, bin_start_ts_ms, session).",
    "Person-seconds of tracker identities; not unique people and not table utilisation.",
)


def heatmap_cells(
    width: int, height: int, cells: Sequence[tuple[int, int, int, int]]
) -> list[list[float]]:
    grid = [[0.0] * width for _ in range(height)]
    for col, row, weight_ms, _ in cells:
        grid[row][col] = round(weight_ms / 1000, 3)
    return grid
