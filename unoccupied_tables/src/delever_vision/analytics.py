"""Table utilization analytics, seating heatmap data, and location-issue flagging.

Computes per-table operational metrics from emitted JSONL table events:
- Occupied time, available clean idle time, uncleared (dirty) time, and unknown time
  (excluding unknown intervals from observed open time).
- Average complete visit duration and turnover count (excluding interrupted/cutoff visits).
- Seating-choice opportunities across comparable clean tables of the same seat_count.
- Transparent location-observation statuses (`normal`, `observing_clean_idle`,
  `flag_for_location_inspection`) — leaving the underlying cause open for manager review.
- Seating utilization heatmap JSON payload + optional visual PNG overlay.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from statistics import median
from typing import Literal, Sequence

import cv2
import numpy as np
from pydantic import BaseModel, Field

from delever_vision.config import CameraConfig, Point2D, TableConfig
from delever_vision.events import DISMISSAL_REASONS, TableEvent, TableState
from delever_vision.geometry import denormalize_polygon


LocationStatus = Literal[
    "normal",
    "observing_clean_idle",
    "flag_for_location_inspection",
    "insufficient_data",
]


class AnalyticsConfig(BaseModel):
    """Thresholds for comparable underused-table / location-issue flagging."""

    min_seating_visit_ms: int = Field(
        default=60000,
        ge=1000,
        description="Minimum occupied duration (ms) to count as a real seating choice & visit (filters lingering waiters/passersby)",
    )
    min_choice_opportunities: int = Field(
        default=10,
        ge=2,
        description="Minimum same-capacity choice opportunities before raising a confirmed location flag",
    )
    min_comparable_cases: int = Field(
        default=2,
        ge=1,
        description="Minimum separate runs/shifts where a clean table is underused before multi-case confirmation",
    )
    underused_selection_ratio: float = Field(
        default=0.50,
        gt=0.0,
        le=1.0,
        description="Flag if observed selection rate <= this fraction of expected random rate",
    )
    min_observed_ms_for_idle_flag: int = Field(
        default=30 * 60 * 1000,
        ge=1000,
        description="Minimum observed open time (ms) before flagging purely from clean-idle disparity",
    )
    idle_disparity_ratio: float = Field(
        default=0.40,
        gt=0.0,
        le=1.0,
        description="Flag if table occupancy_utilization <= this fraction of same-size peer mean",
    )
    min_clear_idle_share_for_flag: float = Field(
        default=0.60,
        ge=0.0,
        le=1.0,
        description="Table must spend at least this share of observed time visibly clear (not dirty)",
    )
    min_peer_utilization_for_flag: float = Field(
        default=0.25,
        ge=0.0,
        le=1.0,
        description="Same-size peers must be meaningfully used before blaming a quiet table's location",
    )


class TableAnalyticsSummary(BaseModel):
    table_id: str
    zone: str
    seat_count: int
    excluded: bool = False
    current_state: str

    # Durations (ms and minutes)
    occupied_ms: int
    available_idle_ms: int
    idle_while_people_present_ms: int = 0
    uncleared_ms: int
    unknown_ms: int
    observed_open_ms: int

    occupied_minutes: float
    available_idle_minutes: float
    idle_while_people_present_minutes: float = 0.0
    uncleared_minutes: float
    unknown_minutes: float
    observed_open_minutes: float

    # Utilization shares (denominator = observed_open_ms, unknown excluded)
    occupancy_utilization: float
    available_idle_share: float
    uncleared_share: float
    unknown_share: float

    # Visit & turnover metrics (complete visits only)
    turnover_count: int
    brief_interruptions_ignored: int = 0
    avg_complete_visit_ms: int | None = None
    avg_complete_visit_minutes: float | None = None

    # Cleaning incident metrics
    incidents_opened: int
    incidents_resolved: int
    incidents_dismissed: int = 0
    incidents_unresolved: int
    review_needed_count: int
    median_cleaning_delay_ms: int | None = None

    # Seating-choice & location-observation tracking
    choice_opportunities: int
    choice_selected: int
    selection_rate: float | None = None
    expected_random_rate: float | None = None
    cases_observed: int = 1
    cases_underused: int = 0
    location_observation_status: LocationStatus
    location_observation_note: str


class HeatmapTableCell(BaseModel):
    table_id: str
    zone: str
    seat_count: int
    table_outline: list[Point2D]
    occupancy_utilization: float
    available_idle_share: float
    uncleared_share: float
    unknown_share: float
    current_state: str
    location_observation_status: LocationStatus


class LowAttentionTableEntry(BaseModel):
    """Seat/table that remained clean & unoccupied for a long period while people occupied other tables."""

    table_id: str
    zone: str
    seat_count: int
    idle_while_people_present_ms: int
    idle_while_people_present_minutes: float
    available_idle_share: float
    occupancy_utilization: float
    room_other_tables_mean_utilization: float | None = None
    status: Literal["low_attention_confirmed", "low_attention_detected", "observing"]
    reason: str


class ShiftAnalyticsReport(BaseModel):
    run_id: str
    camera_id: str
    clip_id: str
    cases_compared: int = 1
    case_run_ids: list[str] = Field(default_factory=list)
    window_start_ms: int
    window_end_ms: int
    monitored_duration_ms: int
    tables: list[TableAnalyticsSummary]
    seating_heatmap: list[HeatmapTableCell]
    flagged_for_location_inspection: list[str]
    observing_for_location_issues: list[str]
    notes: list[str] = Field(default_factory=list)
    low_attention_seats: list[LowAttentionTableEntry] = Field(default_factory=list)


@dataclass
class _TableTracker:
    cfg: TableConfig
    state: TableState = TableState.UNKNOWN
    last_ts_ms: int = 0
    occupied_ms: int = 0
    clear_ms: int = 0
    idle_while_people_present_ms: int = 0
    dirty_ms: int = 0
    unknown_ms: int = 0

    # Visit tracking
    active_visit_start_ms: int | None = None
    visit_interrupted: bool = False
    complete_visit_durations_ms: list[int] = None  # type: ignore[assignment]
    brief_interruptions_ignored: int = 0
    pending_choice_candidates: list[str] | None = None

    # Choice opportunity tracking
    choice_opportunities: int = 0
    choice_selected: int = 0
    expected_selections_sum: float = 0.0

    # Incident tracking
    opened_incidents: set[str] = None  # type: ignore[assignment]
    resolved_incidents: set[str] = None  # type: ignore[assignment]
    dismissed_incidents: set[str] = None  # type: ignore[assignment]
    review_incidents: set[str] = None  # type: ignore[assignment]
    cleaning_delays_ms: list[int] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        self.complete_visit_durations_ms = []
        self.opened_incidents = set()
        self.resolved_incidents = set()
        self.dismissed_incidents = set()
        self.review_incidents = set()
        self.cleaning_delays_ms = []

    def advance_to(self, ts_ms: int, *, other_table_occupied: bool = False) -> None:
        dt = max(0, ts_ms - self.last_ts_ms)
        if dt > 0:
            if self.state == TableState.OCCUPIED:
                self.occupied_ms += dt
            elif self.state == TableState.CLEAR:
                self.clear_ms += dt
                if other_table_occupied:
                    self.idle_while_people_present_ms += dt
            elif self.state == TableState.DIRTY:
                self.dirty_ms += dt
            else:
                self.unknown_ms += dt
        self.last_ts_ms = max(self.last_ts_ms, ts_ms)


def _build_low_attention_seats(
    table_summaries: Sequence[TableAnalyticsSummary],
) -> list[LowAttentionTableEntry]:
    """Summarize seats/tables left clean & unoccupied while people occupied other tables."""
    entries: list[LowAttentionTableEntry] = []
    active = [t for t in table_summaries if not t.excluded and t.observed_open_ms > 0]
    for ts in active:
        other_utils = [o.occupancy_utilization for o in active if o.table_id != ts.table_id]
        other_mean = (sum(other_utils) / len(other_utils)) if other_utils else None

        # Skip tables that were mostly dirty (cleaning delay, not lack of guest attention)
        if ts.uncleared_share >= 0.30 and ts.available_idle_share < 0.45:
            continue

        idle_busy_ms = ts.idle_while_people_present_ms
        idle_busy_min = round(idle_busy_ms / 60000.0, 2)
        idle_busy_share = (idle_busy_ms / ts.observed_open_ms) if ts.observed_open_ms > 0 else 0.0

        status: Literal["low_attention_confirmed", "low_attention_detected", "observing"] | None = None
        if ts.location_observation_status == "flag_for_location_inspection":
            status = "low_attention_confirmed"
        elif (
            idle_busy_ms >= 90_000
            and idle_busy_share >= 0.40
            and other_mean is not None
            and other_mean >= 0.25
            and ts.occupancy_utilization <= other_mean * 0.65
        ):
            status = "low_attention_detected"
        elif ts.location_observation_status == "observing_clean_idle":
            status = "observing"

        if status is None:
            continue

        other_pct = f"{other_mean * 100:.0f}%" if other_mean is not None else "n/a"
        reason = (
            f"Table {ts.table_id} ({ts.zone}, {ts.seat_count} seats) stayed clean and unoccupied for "
            f"{idle_busy_min:.2f} min ({ts.available_idle_share * 100:.0f}% clean idle, "
            f"{ts.occupancy_utilization * 100:.0f}% occupied) while other tables had guests "
            f"(other tables avg {other_pct} occupied)."
        )
        entries.append(
            LowAttentionTableEntry(
                table_id=ts.table_id,
                zone=ts.zone,
                seat_count=ts.seat_count,
                idle_while_people_present_ms=idle_busy_ms,
                idle_while_people_present_minutes=idle_busy_min,
                available_idle_share=ts.available_idle_share,
                occupancy_utilization=ts.occupancy_utilization,
                room_other_tables_mean_utilization=(
                    round(other_mean, 4) if other_mean is not None else None
                ),
                status=status,
                reason=reason,
            )
        )
    entries.sort(key=lambda e: (-e.idle_while_people_present_ms, e.table_id))
    return entries


def compute_table_analytics(
    camera_config: CameraConfig,
    events: Sequence[TableEvent],
    *,
    window_start_ms: int = 0,
    window_end_ms: int | None = None,
    analytics_config: AnalyticsConfig | None = None,
    run_id: str | None = None,
) -> ShiftAnalyticsReport:
    """Compute per-table utilization, visit stats, heatmap cells, and location flags."""
    acfg = analytics_config or AnalyticsConfig()
    sorted_events = sorted(events, key=lambda e: (e.ts_ms, e.table_id, e.event_id))

    if window_end_ms is None:
        window_end_ms = max((e.ts_ms for e in sorted_events), default=window_start_ms)
    window_end_ms = max(window_end_ms, window_start_ms)
    monitored_ms = max(0, window_end_ms - window_start_ms)

    resolved_run_id = run_id or (sorted_events[0].run_id if sorted_events else "unknown_run")

    trackers: dict[str, _TableTracker] = {
        t.table_id: _TableTracker(cfg=t, state=TableState.UNKNOWN, last_ts_ms=window_start_ms)
        for t in camera_config.tables
    }

    def _commit_pending_choice(chosen_id: str, candidates: list[str] | None) -> None:
        if not candidates or len(candidates) < 2:
            return
        k = len(candidates)
        for cid in candidates:
            if cid in trackers:
                trackers[cid].choice_opportunities += 1
                trackers[cid].expected_selections_sum += 1.0 / k
        trackers[chosen_id].choice_selected += 1

    for ev in sorted_events:
        if ev.table_id not in trackers:
            continue
        if ev.ts_ms < window_start_ms or ev.ts_ms > window_end_ms:
            continue

        # Advance all tables to ev.ts_ms so room-wide seating choice snapshots are synchronized
        occupied_tids = {
            tid for tid, t_tr in trackers.items() if t_tr.state == TableState.OCCUPIED
        }
        for tid, tr in trackers.items():
            other_occ = bool(occupied_tids - {tid})
            tr.advance_to(ev.ts_ms, other_table_occupied=other_occ)

        tr = trackers[ev.table_id]

        if ev.type == "table_state" and ev.state is not None:
            prev_state = tr.state
            new_state = ev.state

            # Capture pending seating-choice snapshot when a clean table becomes occupied.
            # Only committed if the occupied episode lasts >= min_seating_visit_ms so
            # lingering waiters or passersby never corrupt location-issue flagging.
            if (
                new_state == TableState.OCCUPIED
                and prev_state == TableState.CLEAR
                and not tr.cfg.excluded
                and ev.reason not in {"initial_observation", "visibility_restored", "reoccupied_before_clearing"}
            ):
                same_size_clear = [
                    other.cfg.table_id
                    for other in trackers.values()
                    if not other.cfg.excluded
                    and other.cfg.seat_count == tr.cfg.seat_count
                    and other.state == TableState.CLEAR
                ]
                tr.pending_choice_candidates = same_size_clear if len(same_size_clear) >= 2 else None

            # Visit lifecycle tracking (only genuine, complete, uninterrupted visits count)
            if new_state == TableState.OCCUPIED:
                if prev_state in {TableState.CLEAR, TableState.DIRTY}:
                    tr.active_visit_start_ms = ev.ts_ms
                    tr.visit_interrupted = False
                elif prev_state == TableState.UNKNOWN and tr.active_visit_start_ms is None:
                    # Cut off at start of recording -> incomplete
                    tr.active_visit_start_ms = None
                    tr.visit_interrupted = True
                    tr.pending_choice_candidates = None
            elif prev_state == TableState.OCCUPIED:
                if new_state in {TableState.CLEAR, TableState.DIRTY}:
                    if tr.active_visit_start_ms is not None:
                        dur = ev.ts_ms - tr.active_visit_start_ms
                        if dur >= acfg.min_seating_visit_ms:
                            _commit_pending_choice(tr.cfg.table_id, tr.pending_choice_candidates)
                            if not tr.visit_interrupted:
                                tr.complete_visit_durations_ms.append(dur)
                        else:
                            # Short blip (lingering waiter / passerby) -> ignore for choices & turnovers
                            tr.brief_interruptions_ignored += 1
                    tr.active_visit_start_ms = None
                    tr.visit_interrupted = False
                    tr.pending_choice_candidates = None
                elif new_state == TableState.UNKNOWN:
                    # Mark visit as interrupted by unknown gap
                    tr.visit_interrupted = True

            tr.state = new_state

        elif ev.type == "cleaning_opened" and ev.incident_id:
            tr.opened_incidents.add(ev.incident_id)
        elif ev.incident_id and (
            ev.type == "cleaning_dismissed"
            or (ev.type == "cleaning_resolved" and ev.reason in DISMISSAL_REASONS)
        ):
            # Monitoring switched off: not a cleaning, never a cleaning delay (contract 1.1;
            # the legacy form was a cleaning_resolved with reason dirty_disabled_by_system).
            tr.dismissed_incidents.add(ev.incident_id)
        elif ev.type == "cleaning_resolved" and ev.incident_id:
            tr.resolved_incidents.add(ev.incident_id)
            if ev.duration_ms is not None and ev.duration_ms >= 0:
                tr.cleaning_delays_ms.append(ev.duration_ms)
        elif ev.type == "review_needed" and ev.incident_id:
            tr.review_incidents.add(ev.incident_id)

    # Flush remaining duration up to window_end_ms and commit still-active real visits' choices
    occupied_tids_end = {
        tid for tid, t_tr in trackers.items() if t_tr.state == TableState.OCCUPIED
    }
    for tid, tr in trackers.items():
        tr.advance_to(window_end_ms, other_table_occupied=bool(occupied_tids_end - {tid}))
        if (
            tr.state == TableState.OCCUPIED
            and tr.active_visit_start_ms is not None
            and (window_end_ms - tr.active_visit_start_ms) >= acfg.min_seating_visit_ms
        ):
            _commit_pending_choice(tr.cfg.table_id, tr.pending_choice_candidates)
            tr.pending_choice_candidates = None

    # Precompute peer utilization per seat_count for comparable location checks
    util_by_table: dict[str, float] = {}
    for tid, tr in trackers.items():
        obs_ms = tr.occupied_ms + tr.clear_ms + tr.dirty_ms
        util_by_table[tid] = (tr.occupied_ms / obs_ms) if obs_ms > 0 else 0.0

    peer_utils_by_seats: dict[int, list[tuple[str, float]]] = {}
    for tid, tr in trackers.items():
        obs_ms = tr.occupied_ms + tr.clear_ms + tr.dirty_ms
        if not tr.cfg.excluded and obs_ms > 0:
            peer_utils_by_seats.setdefault(tr.cfg.seat_count, []).append((tid, util_by_table[tid]))

    table_summaries: list[TableAnalyticsSummary] = []
    heatmap_cells: list[HeatmapTableCell] = []
    flagged_ids: list[str] = []
    observing_ids: list[str] = []

    for tcfg in camera_config.tables:
        tr = trackers[tcfg.table_id]
        obs_ms = tr.occupied_ms + tr.clear_ms + tr.dirty_ms
        total_ms = obs_ms + tr.unknown_ms

        occ_util = (tr.occupied_ms / obs_ms) if obs_ms > 0 else 0.0
        clear_share = (tr.clear_ms / obs_ms) if obs_ms > 0 else 0.0
        dirty_share = (tr.dirty_ms / obs_ms) if obs_ms > 0 else 0.0
        unk_share = (tr.unknown_ms / total_ms) if total_ms > 0 else 0.0

        avg_visit_ms = (
            int(round(sum(tr.complete_visit_durations_ms) / len(tr.complete_visit_durations_ms)))
            if tr.complete_visit_durations_ms
            else None
        )
        med_delay_ms = (
            int(round(median(tr.cleaning_delays_ms))) if tr.cleaning_delays_ms else None
        )

        sel_rate = (
            (tr.choice_selected / tr.choice_opportunities)
            if tr.choice_opportunities > 0
            else None
        )
        exp_rate = (
            (tr.expected_selections_sum / tr.choice_opportunities)
            if tr.choice_opportunities > 0
            else None
        )

        # Peer occupancy comparison among other tables of the same seat_count
        other_peers = [
            u for peer_id, u in peer_utils_by_seats.get(tcfg.seat_count, [])
            if peer_id != tcfg.table_id
        ]
        peer_mean_util = (sum(other_peers) / len(other_peers)) if other_peers else None

        loc_status, loc_note = _evaluate_location_status(
            tr=tr,
            obs_ms=obs_ms,
            occ_util=occ_util,
            clear_share=clear_share,
            dirty_share=dirty_share,
            sel_rate=sel_rate,
            exp_rate=exp_rate,
            peer_mean_util=peer_mean_util,
            acfg=acfg,
        )

        if loc_status == "flag_for_location_inspection":
            flagged_ids.append(tcfg.table_id)
        elif loc_status == "observing_clean_idle":
            observing_ids.append(tcfg.table_id)

        unresolved = len(
            tr.opened_incidents
            - tr.resolved_incidents
            - tr.review_incidents
            - tr.dismissed_incidents
        )

        summary = TableAnalyticsSummary(
            table_id=tcfg.table_id,
            zone=tcfg.zone,
            seat_count=tcfg.seat_count,
            excluded=tcfg.excluded,
            current_state=tr.state.value,
            occupied_ms=tr.occupied_ms,
            available_idle_ms=tr.clear_ms,
            idle_while_people_present_ms=tr.idle_while_people_present_ms,
            uncleared_ms=tr.dirty_ms,
            unknown_ms=tr.unknown_ms,
            observed_open_ms=obs_ms,
            occupied_minutes=round(tr.occupied_ms / 60000.0, 2),
            available_idle_minutes=round(tr.clear_ms / 60000.0, 2),
            idle_while_people_present_minutes=round(tr.idle_while_people_present_ms / 60000.0, 2),
            uncleared_minutes=round(tr.dirty_ms / 60000.0, 2),
            unknown_minutes=round(tr.unknown_ms / 60000.0, 2),
            observed_open_minutes=round(obs_ms / 60000.0, 2),
            occupancy_utilization=round(occ_util, 4),
            available_idle_share=round(clear_share, 4),
            uncleared_share=round(dirty_share, 4),
            unknown_share=round(unk_share, 4),
            turnover_count=len(tr.complete_visit_durations_ms),
            brief_interruptions_ignored=tr.brief_interruptions_ignored,
            avg_complete_visit_ms=avg_visit_ms,
            avg_complete_visit_minutes=(
                round(avg_visit_ms / 60000.0, 2) if avg_visit_ms is not None else None
            ),
            incidents_opened=len(tr.opened_incidents),
            incidents_resolved=len(tr.resolved_incidents),
            incidents_dismissed=len(tr.dismissed_incidents),
            incidents_unresolved=unresolved,
            review_needed_count=len(tr.review_incidents),
            median_cleaning_delay_ms=med_delay_ms,
            choice_opportunities=tr.choice_opportunities,
            choice_selected=tr.choice_selected,
            selection_rate=round(sel_rate, 4) if sel_rate is not None else None,
            expected_random_rate=round(exp_rate, 4) if exp_rate is not None else None,
            location_observation_status=loc_status,
            location_observation_note=loc_note,
        )
        table_summaries.append(summary)

        heatmap_cells.append(
            HeatmapTableCell(
                table_id=tcfg.table_id,
                zone=tcfg.zone,
                seat_count=tcfg.seat_count,
                table_outline=tcfg.table_outline,
                occupancy_utilization=summary.occupancy_utilization,
                available_idle_share=summary.available_idle_share,
                uncleared_share=summary.uncleared_share,
                unknown_share=summary.unknown_share,
                current_state=summary.current_state,
                location_observation_status=loc_status,
            )
        )

    notes = [
        "Occupancy utilization excludes unknown intervals (occupied / observed_open).",
        "Uncleared (dirty) time is reported separately so dirty delays are not misread as location avoidance.",
        "Location inspection flags leave the root cause open (check glare, draught, noise, lighting, or access).",
    ]

    return ShiftAnalyticsReport(
        run_id=resolved_run_id,
        camera_id=camera_config.camera_id,
        clip_id=camera_config.clip_id,
        cases_compared=1,
        case_run_ids=[resolved_run_id],
        window_start_ms=window_start_ms,
        window_end_ms=window_end_ms,
        monitored_duration_ms=monitored_ms,
        tables=table_summaries,
        seating_heatmap=heatmap_cells,
        flagged_for_location_inspection=flagged_ids,
        observing_for_location_issues=observing_ids,
        notes=notes,
        low_attention_seats=_build_low_attention_seats(table_summaries),
    )


def compute_multi_run_analytics(
    camera_config: CameraConfig,
    runs: Sequence[tuple[str, Sequence[TableEvent], int | None]],
    *,
    analytics_config: AnalyticsConfig | None = None,
) -> ShiftAnalyticsReport:
    """Aggregate and compare table utilization & location flags across multiple cases/shifts."""
    if not runs:
        raise ValueError("compute_multi_run_analytics requires at least one run")
    acfg = analytics_config or AnalyticsConfig()

    case_reports: list[ShiftAnalyticsReport] = []
    for run_id, events, end_ms in runs:
        case_reports.append(
            compute_table_analytics(
                camera_config,
                events,
                window_start_ms=0,
                window_end_ms=end_ms,
                analytics_config=acfg,
                run_id=run_id,
            )
        )

    if len(case_reports) == 1:
        return case_reports[0]

    # Aggregate per table across all compared cases
    agg_by_tid: dict[str, dict[str, float | int | list[int] | str]] = {}
    for tcfg in camera_config.tables:
        agg_by_tid[tcfg.table_id] = {
            "occupied_ms": 0,
            "available_idle_ms": 0,
            "idle_while_people_present_ms": 0,
            "uncleared_ms": 0,
            "unknown_ms": 0,
            "turnover_count": 0,
            "brief_interruptions_ignored": 0,
            "visit_weighted_sum": 0,
            "incidents_opened": 0,
            "incidents_resolved": 0,
            "incidents_unresolved": 0,
            "review_needed_count": 0,
            "delays": [],
            "choice_opportunities": 0,
            "choice_selected": 0,
            "expected_sel_sum": 0.0,
            "cases_observed": 0,
            "cases_underused": 0,
            "last_state": "unknown",
        }

    total_monitored_ms = 0
    for rep in case_reports:
        total_monitored_ms += rep.monitored_duration_ms
        for ts in rep.tables:
            a = agg_by_tid[ts.table_id]
            a["occupied_ms"] = int(a["occupied_ms"]) + ts.occupied_ms
            a["available_idle_ms"] = int(a["available_idle_ms"]) + ts.available_idle_ms
            a["idle_while_people_present_ms"] = (
                int(a["idle_while_people_present_ms"]) + ts.idle_while_people_present_ms
            )
            a["uncleared_ms"] = int(a["uncleared_ms"]) + ts.uncleared_ms
            a["unknown_ms"] = int(a["unknown_ms"]) + ts.unknown_ms
            a["turnover_count"] = int(a["turnover_count"]) + ts.turnover_count
            a["brief_interruptions_ignored"] = (
                int(a["brief_interruptions_ignored"]) + ts.brief_interruptions_ignored
            )
            if ts.avg_complete_visit_ms is not None and ts.turnover_count > 0:
                a["visit_weighted_sum"] = int(a["visit_weighted_sum"]) + (
                    ts.avg_complete_visit_ms * ts.turnover_count
                )
            a["incidents_opened"] = int(a["incidents_opened"]) + ts.incidents_opened
            a["incidents_resolved"] = int(a["incidents_resolved"]) + ts.incidents_resolved
            a["incidents_unresolved"] = int(a["incidents_unresolved"]) + ts.incidents_unresolved
            a["review_needed_count"] = int(a["review_needed_count"]) + ts.review_needed_count
            if ts.median_cleaning_delay_ms is not None:
                a["delays"].append(ts.median_cleaning_delay_ms)  # type: ignore[union-attr]
            a["choice_opportunities"] = int(a["choice_opportunities"]) + ts.choice_opportunities
            a["choice_selected"] = int(a["choice_selected"]) + ts.choice_selected
            if ts.expected_random_rate is not None and ts.choice_opportunities > 0:
                a["expected_sel_sum"] = float(a["expected_sel_sum"]) + (
                    ts.expected_random_rate * ts.choice_opportunities
                )
            if ts.observed_open_ms > 0:
                a["cases_observed"] = int(a["cases_observed"]) + 1
            if ts.location_observation_status in {
                "observing_clean_idle",
                "flag_for_location_inspection",
            }:
                a["cases_underused"] = int(a["cases_underused"]) + 1
            a["last_state"] = ts.current_state

    # Peer utilizations across aggregated cases
    peer_utils_by_seats: dict[int, list[tuple[str, float]]] = {}
    for tcfg in camera_config.tables:
        a = agg_by_tid[tcfg.table_id]
        obs_ms = int(a["occupied_ms"]) + int(a["available_idle_ms"]) + int(a["uncleared_ms"])
        if not tcfg.excluded and obs_ms > 0:
            peer_utils_by_seats.setdefault(tcfg.seat_count, []).append(
                (tcfg.table_id, int(a["occupied_ms"]) / obs_ms)
            )

    tables_out: list[TableAnalyticsSummary] = []
    heatmap_out: list[HeatmapTableCell] = []
    flagged_ids: list[str] = []
    observing_ids: list[str] = []

    for tcfg in camera_config.tables:
        a = agg_by_tid[tcfg.table_id]
        occ_ms = int(a["occupied_ms"])
        clr_ms = int(a["available_idle_ms"])
        drt_ms = int(a["uncleared_ms"])
        unk_ms = int(a["unknown_ms"])
        obs_ms = occ_ms + clr_ms + drt_ms
        tot_ms = obs_ms + unk_ms

        occ_util = (occ_ms / obs_ms) if obs_ms > 0 else 0.0
        clear_share = (clr_ms / obs_ms) if obs_ms > 0 else 0.0
        dirty_share = (drt_ms / obs_ms) if obs_ms > 0 else 0.0
        unk_share = (unk_ms / tot_ms) if tot_ms > 0 else 0.0

        opps = int(a["choice_opportunities"])
        sels = int(a["choice_selected"])
        sel_rate = (sels / opps) if opps > 0 else None
        exp_rate = (float(a["expected_sel_sum"]) / opps) if opps > 0 else None
        cases_obs = int(a["cases_observed"])
        cases_und = int(a["cases_underused"])

        other_peers = [
            u for pid, u in peer_utils_by_seats.get(tcfg.seat_count, []) if pid != tcfg.table_id
        ]
        peer_mean = (sum(other_peers) / len(other_peers)) if other_peers else None

        # Multi-case location decision: requires repeated underuse across >= min_comparable_cases
        loc_status: LocationStatus = "normal"
        loc_note = f"Consistent across {cases_obs} compared case(s)."
        if tcfg.excluded or obs_ms == 0:
            loc_status = "insufficient_data"
            loc_note = "Table excluded or unobservable across compared cases."
        elif dirty_share >= 0.30 and clear_share < acfg.min_clear_idle_share_for_flag:
            loc_status = "normal"
            loc_note = (
                f"Low utilization overlaps with {dirty_share * 100:.0f}% uncleared time across "
                f"{cases_obs} cases; fix clearing delays before judging location."
            )
        else:
            choice_underused = (
                sel_rate is not None
                and exp_rate is not None
                and opps >= acfg.min_choice_opportunities
                and sel_rate <= exp_rate * acfg.underused_selection_ratio
            )
            idle_underused = (
                peer_mean is not None
                and peer_mean >= acfg.min_peer_utilization_for_flag
                and clear_share >= acfg.min_clear_idle_share_for_flag
                and occ_util <= peer_mean * acfg.idle_disparity_ratio
            )
            if (choice_underused or idle_underused) and cases_und >= acfg.min_comparable_cases:
                loc_status = "flag_for_location_inspection"
                loc_note = (
                    f"Confirmed across {cases_und}/{cases_obs} cases: occupied {occ_util * 100:.0f}% "
                    f"(clean {clear_share * 100:.0f}%), chosen {sels}/{opps}. Inspect location (cause open)."
                )
            elif cases_und > 0 or (clear_share >= acfg.min_clear_idle_share_for_flag and occ_util < 0.15):
                loc_status = "observing_clean_idle"
                loc_note = (
                    f"Observing across cases ({cases_und}/{acfg.min_comparable_cases} underused cases, "
                    f"{opps}/{acfg.min_choice_opportunities} opportunities)."
                )

        if loc_status == "flag_for_location_inspection":
            flagged_ids.append(tcfg.table_id)
        elif loc_status == "observing_clean_idle":
            observing_ids.append(tcfg.table_id)

        turnovers = int(a["turnover_count"])
        avg_visit_ms = int(round(int(a["visit_weighted_sum"]) / turnovers)) if turnovers > 0 else None
        delays: list[int] = a["delays"]  # type: ignore[assignment]
        med_delay = int(round(median(delays))) if delays else None

        summary = TableAnalyticsSummary(
            table_id=tcfg.table_id,
            zone=tcfg.zone,
            seat_count=tcfg.seat_count,
            excluded=tcfg.excluded,
            current_state=str(a["last_state"]),
            occupied_ms=occ_ms,
            available_idle_ms=clr_ms,
            idle_while_people_present_ms=int(a["idle_while_people_present_ms"]),
            uncleared_ms=drt_ms,
            unknown_ms=unk_ms,
            observed_open_ms=obs_ms,
            occupied_minutes=round(occ_ms / 60000.0, 2),
            available_idle_minutes=round(clr_ms / 60000.0, 2),
            idle_while_people_present_minutes=round(
                int(a["idle_while_people_present_ms"]) / 60000.0, 2
            ),
            uncleared_minutes=round(drt_ms / 60000.0, 2),
            unknown_minutes=round(unk_ms / 60000.0, 2),
            observed_open_minutes=round(obs_ms / 60000.0, 2),
            occupancy_utilization=round(occ_util, 4),
            available_idle_share=round(clear_share, 4),
            uncleared_share=round(dirty_share, 4),
            unknown_share=round(unk_share, 4),
            turnover_count=turnovers,
            brief_interruptions_ignored=int(a["brief_interruptions_ignored"]),
            avg_complete_visit_ms=avg_visit_ms,
            avg_complete_visit_minutes=(
                round(avg_visit_ms / 60000.0, 2) if avg_visit_ms is not None else None
            ),
            incidents_opened=int(a["incidents_opened"]),
            incidents_resolved=int(a["incidents_resolved"]),
            incidents_unresolved=int(a["incidents_unresolved"]),
            review_needed_count=int(a["review_needed_count"]),
            median_cleaning_delay_ms=med_delay,
            choice_opportunities=opps,
            choice_selected=sels,
            selection_rate=round(sel_rate, 4) if sel_rate is not None else None,
            expected_random_rate=round(exp_rate, 4) if exp_rate is not None else None,
            cases_observed=cases_obs,
            cases_underused=cases_und,
            location_observation_status=loc_status,
            location_observation_note=loc_note,
        )
        tables_out.append(summary)
        heatmap_out.append(
            HeatmapTableCell(
                table_id=tcfg.table_id,
                zone=tcfg.zone,
                seat_count=tcfg.seat_count,
                table_outline=tcfg.table_outline,
                occupancy_utilization=summary.occupancy_utilization,
                available_idle_share=summary.available_idle_share,
                uncleared_share=summary.uncleared_share,
                unknown_share=summary.unknown_share,
                current_state=summary.current_state,
                location_observation_status=loc_status,
            )
        )

    case_ids = [r.run_id for r in case_reports]
    return ShiftAnalyticsReport(
        run_id=f"multi_{len(case_reports)}_cases",
        camera_id=camera_config.camera_id,
        clip_id=camera_config.clip_id,
        cases_compared=len(case_reports),
        case_run_ids=case_ids,
        window_start_ms=0,
        window_end_ms=total_monitored_ms,
        monitored_duration_ms=total_monitored_ms,
        tables=tables_out,
        seating_heatmap=heatmap_out,
        flagged_for_location_inspection=flagged_ids,
        observing_for_location_issues=observing_ids,
        notes=[
            f"Aggregated across {len(case_reports)} comparable cases: {case_ids}.",
            f"Location inspection requires repeated underuse across >= {acfg.min_comparable_cases} cases.",
            "Uncleared (dirty) time is kept separate so clearing delays never masquerade as location issues.",
        ],
        low_attention_seats=_build_low_attention_seats(tables_out),
    )


def _evaluate_location_status(
    *,
    tr: _TableTracker,
    obs_ms: int,
    occ_util: float,
    clear_share: float,
    dirty_share: float,
    sel_rate: float | None,
    exp_rate: float | None,
    peer_mean_util: float | None,
    acfg: AnalyticsConfig,
) -> tuple[LocationStatus, str]:
    if tr.cfg.excluded or obs_ms == 0:
        return "insufficient_data", "Table excluded or no observable non-unknown intervals."

    # Guardrail: if table spent substantial time dirty rather than clean, do not blame location
    if dirty_share >= 0.30 and clear_share < acfg.min_clear_idle_share_for_flag:
        return (
            "normal",
            f"Low utilization overlaps with {dirty_share * 100:.0f}% uncleared time; resolve clearing delays before judging location.",
        )

    # Criterion 1: Comparable same-size seating choices reached minimum sample size
    if (
        sel_rate is not None
        and exp_rate is not None
        and tr.choice_opportunities >= acfg.min_choice_opportunities
    ):
        if sel_rate <= exp_rate * acfg.underused_selection_ratio:
            return (
                "flag_for_location_inspection",
                f"Chosen {tr.choice_selected}/{tr.choice_opportunities} times ({sel_rate * 100:.0f}% vs {exp_rate * 100:.0f}% expected among same-size clean tables). Inspect location (cause open).",
            )
        return (
            "normal",
            f"Chosen {tr.choice_selected}/{tr.choice_opportunities} times ({sel_rate * 100:.0f}% vs {exp_rate * 100:.0f}% expected).",
        )

    # Criterion 2: Long clean-idle disparity vs actively used same-size peers
    if (
        peer_mean_util is not None
        and peer_mean_util >= acfg.min_peer_utilization_for_flag
        and clear_share >= acfg.min_clear_idle_share_for_flag
        and occ_util <= peer_mean_util * acfg.idle_disparity_ratio
    ):
        if obs_ms >= acfg.min_observed_ms_for_idle_flag:
            return (
                "flag_for_location_inspection",
                f"Occupied {occ_util * 100:.0f}% vs {peer_mean_util * 100:.0f}% for other {tr.cfg.seat_count}-seat tables while clean {clear_share * 100:.0f}% of observed time. Inspect location (cause open).",
            )
        return (
            "observing_clean_idle",
            f"Observing clean table for potential location issue: {occ_util * 100:.0f}% occupied vs {peer_mean_util * 100:.0f}% same-size peer mean ({tr.choice_opportunities}/{acfg.min_choice_opportunities} choice opportunities collected).",
        )

    # Criterion 3: Early warning while a clean table is repeatedly bypassed (< min opportunities)
    if (
        sel_rate is not None
        and exp_rate is not None
        and tr.choice_opportunities >= 2
        and sel_rate <= exp_rate * acfg.underused_selection_ratio
    ):
        return (
            "observing_clean_idle",
            f"Observing for location issues: chosen {tr.choice_selected}/{tr.choice_opportunities} times (need {acfg.min_choice_opportunities} opportunities to confirm).",
        )

    if (
        tr.state == TableState.CLEAR
        and clear_share >= acfg.min_clear_idle_share_for_flag
        and occ_util < 0.15
        and (
            sel_rate is None
            or exp_rate is None
            or sel_rate <= exp_rate * acfg.underused_selection_ratio
        )
    ):
        return (
            "observing_clean_idle",
            f"Clean and idle {clear_share * 100:.0f}% of observed time; collecting comparable observations before flagging.",
        )

    return "normal", "Utilization within normal range or awaiting comparable peers."


def render_seating_heatmap_png(
    report: ShiftAnalyticsReport,
    out_path: str | Path,
    *,
    background_frame: np.ndarray | None = None,
    width: int = 1280,
    height: int = 720,
) -> Path:
    """Render a color-coded floor seating utilization heatmap with location flags."""
    if background_frame is not None and background_frame.size > 0:
        canvas = background_frame.copy()
        height, width = canvas.shape[:2]
    else:
        canvas = np.full((height, width, 3), 26, dtype=np.uint8)

    overlay = canvas.copy()
    for cell in report.seating_heatmap:
        pts = denormalize_polygon(cell.table_outline, width, height)
        util = max(0.0, min(1.0, cell.occupancy_utilization))
        # Blue/cool = low utilization, Green/warm = medium, Orange/Red = high utilization
        if cell.location_observation_status == "flag_for_location_inspection":
            fill_bgr = (210, 120, 40)  # strong blue-teal highlight for underused clean table
            border_bgr = (255, 220, 0)
        elif cell.location_observation_status == "observing_clean_idle":
            fill_bgr = (180, 150, 70)
            border_bgr = (255, 255, 120)
        else:
            r = int(round(40 + 200 * util))
            g = int(round(190 - 90 * abs(util - 0.5) * 2))
            b = int(round(200 * (1.0 - util)))
            fill_bgr = (b, g, r)
            border_bgr = (240, 240, 240)

        cv2.fillPoly(overlay, [pts], fill_bgr)
        cv2.polylines(canvas, [pts], True, border_bgr, 2)

    cv2.addWeighted(overlay, 0.45, canvas, 0.55, 0, canvas)

    for cell in report.seating_heatmap:
        pts = denormalize_polygon(cell.table_outline, width, height)
        cx = int(np.mean(pts[:, 0]))
        cy = int(np.mean(pts[:, 1]))
        line1 = f"{cell.table_id} ({cell.seat_count}s): {cell.occupancy_utilization * 100:.0f}% occ"
        line2 = f"clean {cell.available_idle_share * 100:.0f}% | dirty {cell.uncleared_share * 100:.0f}%"
        badge = ""
        if cell.location_observation_status == "flag_for_location_inspection":
            badge = "INSPECT LOCATION"
        elif cell.location_observation_status == "observing_clean_idle":
            badge = "OBSERVING (CLEAN)"

        x0 = max(8, cx - 75)
        cv2.putText(canvas, line1, (x0, max(20, cy - 8)), cv2.FONT_HERSHEY_SIMPLEX, 0.50, (255, 255, 255), 2)
        cv2.putText(canvas, line2, (x0, min(height - 24, cy + 12)), cv2.FONT_HERSHEY_SIMPLEX, 0.43, (230, 230, 230), 1)
        if badge:
            cv2.putText(canvas, badge, (x0, min(height - 6, cy + 30)), cv2.FONT_HERSHEY_SIMPLEX, 0.48, (0, 255, 255), 2)

    # Header bar
    header = (
        f"Seating Utilization Heatmap | {report.camera_id} ({report.run_id}) | "
        f"Flagged: {report.flagged_for_location_inspection or 'none'} | "
        f"Observing: {report.observing_for_location_issues or 'none'}"
    )
    cv2.rectangle(canvas, (0, 0), (width, 34), (15, 15, 15), -1)
    cv2.putText(canvas, header, (12, 23), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255, 255, 255), 1)

    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(out), canvas)
    return out


def write_analytics_report(report: ShiftAnalyticsReport, out_path: str | Path) -> Path:
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(report.model_dump_json(indent=2) + "\n", encoding="utf-8")
    return out
