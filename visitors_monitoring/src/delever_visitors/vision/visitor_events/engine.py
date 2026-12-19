"""Streaming, deterministic visitor-event engine.

    TrackedFrameRecord (validated Stage 4A contract, one per processed frame)
      -> observation filter     confirmed tracks only; predicted positions ignored;
                                tentative positions buffered until confirmation
      -> reliability            clipped boxes and occluded floor points carry no position
      -> gate crossings         two-line state machine per track and gate (crossings.py)
      -> sessions               one session per tracker identity and visit
      -> zone visits            debounced polygon membership, dwell, qualification
      -> queue heuristic        sustained slow presence in the queue area
      -> outputs                domain events + analytical records (records.py)

`VisitorEventEngine.process(record)` returns the outputs that became final
with this record; `finish()` closes everything at the end of the input. State
is bounded: tracks are dropped once unobserved for `track_retention_ms`.

Business interpretation limits: a counter interaction is not a purchase; a
missing counter interaction is not proof of no purchase; a lost track is not
a departure; a session is one tracker identity, never a merged person.
"""

import math
from collections import Counter, deque
from dataclasses import dataclass, field
from typing import Literal

from delever_visitors.domain.events import (
    CashierVisitedEvent,
    EnteredEvent,
    ExitedEvent,
    TrackLostEvent,
)
from delever_visitors.domain.identifiers import make_visitor_event_id
from delever_visitors.domain.tracks import TrackedFrameRecord, TrackObservation
from delever_visitors.vision.visitor_events.config import (
    BUSINESS_ZONE_KINDS,
    CameraConfig,
    GateConfig,
    ZoneConfig,
)
from delever_visitors.vision.visitor_events.crossings import (
    GateDecision,
    GateDiagnostics,
    GateTracker,
    RegionGateTracker,
)
from delever_visitors.vision.visitor_events.errors import VisitorEventsInputError
from delever_visitors.vision.visitor_events.geometry import (
    Point,
    centroid,
    distance,
    point_in_polygon,
)
from delever_visitors.vision.visitor_events.records import (
    GateCrossingRecord,
    QueueOutcome,
    QueueSample,
    SessionEnd,
    SessionOrigin,
    SessionRecord,
    SpatialObservation,
    VisitOutcome,
    ZoneEndReason,
    ZoneInteractionRecord,
    ZoneVisitRef,
)

VisitorDomainEvent = EnteredEvent | ExitedEvent | CashierVisitedEvent | TrackLostEvent
Reliability = Literal["reliable", "clipped", "occluded", "unstable"]
VisitState = Literal["out", "entering", "in", "leaving"]


@dataclass(slots=True)
class EngineBatch:
    """Outputs that became final while processing one record (or at the end)."""

    events: list[VisitorDomainEvent] = field(default_factory=list)
    crossings: list[GateCrossingRecord] = field(default_factory=list)
    sessions: list[SessionRecord] = field(default_factory=list)
    interactions: list[ZoneInteractionRecord] = field(default_factory=list)
    spatial: list[SpatialObservation] = field(default_factory=list)
    queue_samples: list[QueueSample] = field(default_factory=list)


@dataclass(slots=True)
class ProcessingStats:
    records: int = 0
    first_ts_ms: int | None = None
    last_ts_ms: int | None = None
    max_record_gap_ms: int = 0
    record_gaps_over_max_gap: int = 0
    observed_positions: int = 0
    confirmed_observations: int = 0
    tentative_buffered: int = 0
    tentative_promoted: int = 0
    tentative_discarded: int = 0
    tentative_overflow: int = 0
    predicted_ignored: int = 0
    unreliable_clipped: int = 0
    unreliable_occluded: int = 0
    unreliable_unstable: int = 0
    clipped_zone_evidence: int = 0
    door_evidence_occluded: int = 0
    exterior_observations: int = 0
    post_exit_observations: int = 0
    tracks_confirmed: int = 0
    tracks_closed_lost: int = 0
    transient_zone_visits: int = 0
    zone_visits_ended_by_gap: int = 0
    frame_size_mismatches: int = 0
    peak_active_tracks: int = 0


@dataclass(slots=True)
class Metrics:
    entries_counted: int = 0
    exits_counted: int = 0
    entries_confirmed_uncounted_gate: int = 0
    exits_confirmed_uncounted_gate: int = 0
    uncertain_entries: Counter[str] = field(default_factory=Counter)
    uncertain_exits: Counter[str] = field(default_factory=Counter)
    # "<gate_id>:<direction>:<confirmed|uncertain>" -> count
    crossings_by_gate: Counter[str] = field(default_factory=Counter)
    sessions_by_origin: Counter[str] = field(default_factory=Counter)
    sessions_by_end: Counter[str] = field(default_factory=Counter)
    completed_visits: int = 0
    completed_with_counter: int = 0
    completed_without_counter: int = 0
    completed_assessable: int = 0
    completed_assessable_with_counter: int = 0
    potentially_unserved: list[str] = field(default_factory=list)
    incomplete_sessions: int = 0
    visit_durations_ms: list[int] = field(default_factory=list)
    counter_interactions: int = 0
    sessions_with_counter: int = 0
    zone_interactions: Counter[str] = field(default_factory=Counter)
    zone_dwell_ms: dict[str, list[int]] = field(default_factory=dict)
    queue_outcomes: Counter[str] = field(default_factory=Counter)
    queue_waits_ms: list[int] = field(default_factory=list)
    queue_peak_waiting: dict[str, int] = field(default_factory=dict)
    queue_peak_ts_ms: dict[str, int] = field(default_factory=dict)
    queue_current_waiting: dict[str, int] = field(default_factory=dict)
    # Integral of the waiting count over observed recording time (ms * people).
    queue_waiting_integral: dict[str, int] = field(default_factory=dict)
    queue_observed_ms: dict[str, int] = field(default_factory=dict)


@dataclass(slots=True)
class _Zone:
    config: ZoneConfig
    points: list[Point]
    enter_ms: int
    exit_ms: int
    min_dwell_ms: int


@dataclass(slots=True)
class _ZoneVisit:
    zone: _Zone
    state: VisitState = "out"
    since: int = 0
    start: int = 0
    last_in: int = 0
    samples: int = 0
    unreliable: int = 0
    max_gap: int = 0
    qualified: bool = False
    history_index: int | None = None
    slow_ms: int = 0
    waiting: bool = False
    start_dist: float | None = None
    last_dist: float | None = None
    last_eval: int = 0
    last_point: Point | None = None
    anchored: bool = False

    def reset(self) -> None:
        self.state = "out"
        self.samples = self.unreliable = self.max_gap = self.slow_ms = 0
        self.qualified = self.waiting = False
        self.history_index = None
        self.start_dist = self.last_dist = None
        self.last_point = None
        self.anchored = False

    @property
    def present(self) -> bool:
        return self.state in ("in", "leaving")


@dataclass(slots=True)
class _PendingQueue:
    visit_end_ts: int
    deadline: int
    record: ZoneInteractionRecord


@dataclass(slots=True)
class _Session:
    session_id: str
    track_id: str
    origin: SessionOrigin
    first_obs_ts: int
    last_obs_ts: int
    visits: list[_ZoneVisit]
    entry: tuple[int, str, bool] | None = None
    exit: tuple[int, str, bool] | None = None
    uncertain_exit_ts: int | None = None
    history: list[list[object]] = field(default_factory=list)
    counter_starts: list[int] = field(default_factory=list)
    queue_status: Literal["candidate", "waiting"] | None = None
    coffee: bool = False
    seating: bool = False
    last_reliable_ts: int | None = None
    reliable_ms: int = 0
    max_reliable_gap: int = 0
    reasons: set[str] = field(default_factory=set)
    pending_queue: list[_PendingQueue] = field(default_factory=list)

    @property
    def has_inside_evidence(self) -> bool:
        return self.entry is not None or bool(self.history)


@dataclass(slots=True)
class _SpatialBin:
    session_id: str | None
    index: int
    sum_x: float = 0.0
    sum_y: float = 0.0
    samples: int = 0
    weight_ms: int = 0


@dataclass(slots=True)
class _Track:
    track_id: str
    first_obs_ts: int
    last_obs_ts: int
    gates: list[GateTracker | RegionGateTracker]
    confirmed: bool = False
    buffer: list[tuple[int, TrackObservation]] = field(default_factory=list)
    last_reliable_ts: int | None = None
    session: _Session | None = None
    sessions_opened: int = 0
    outside: bool = False
    recent: deque[tuple[int, Point]] = field(default_factory=deque)
    spatial: _SpatialBin | None = None
    ref_height: float | None = None
    unstable_since: int | None = None
    unstable_height: float = 0.0


@dataclass(frozen=True, slots=True)
class TrackView:
    """Display state of one track (used by the annotated video only)."""

    track_id: str
    session_id: str | None
    state: str
    reliability: Reliability
    zones: tuple[str, ...]
    queue_status: str | None
    at_counter: bool
    counter_observed: bool


@dataclass(frozen=True, slots=True)
class EngineView:
    ts_ms: int
    entries: int
    exits: int
    queue_waiting: int
    tracks: dict[str, TrackView]
    # (decided_ts_ms, gate_id, direction, status, track_id) of the last few seconds.
    recent_crossings: tuple[tuple[int, str, str, str, str], ...] = ()


class VisitorEventEngine:
    """One engine per run and camera; feed records in timeline order."""

    def __init__(self, config: CameraConfig, *, run_id: str) -> None:
        self.config = config
        self.run_id = run_id
        self.camera_id = config.camera_id
        t = config.thresholds
        self._crossing = t.crossing
        self._zt = t.zones
        self._qt = t.queue
        self._st = t.sessions
        self._reliability_t = t.reliability
        self._edge = t.reliability.edge_margin
        self._spatial_t = t.spatial
        self._gates: tuple[GateConfig, ...] = config.active_gates
        self._zones = [
            _Zone(
                z,
                z.points,
                config.zone_enter_ms(z),
                config.zone_exit_ms(z),
                config.zone_min_dwell_ms(z),
            )
            for z in config.zones
        ]
        self._business = [z for z in self._zones if z.config.kind in BUSINESS_ZONE_KINDS]
        self._occlusion = [z for z in self._zones if z.config.kind == "occlusion"]
        self._accept_clipped = [z for z in self._business if z.config.accept_clipped]
        self._exterior = [z for z in self._zones if z.config.kind == "exterior"]
        self._queue_ids = [z.config.zone_id for z in self._zones if z.config.kind == "queue"]
        counters = [z for z in self._zones if z.config.kind == "counter"]
        self._counter_ref: Point | None = centroid(counters[0].points) if counters else None
        self._counter_dwell = max((z.min_dwell_ms + z.enter_ms for z in counters), default=0)
        self._counter_polys = [z.points for z in counters]
        self._chain_enabled = self._qt.max_chain_gap is not None and bool(counters)
        self._last_queue_ts: int | None = None
        self._tracks: dict[str, _Track] = {}
        self._frame_obs: list[TrackObservation] = []
        self._recent_crossings: deque[tuple[int, str, str, str, str]] = deque(maxlen=8)
        self._input_run_id: str | None = None
        self._origin_ts: int | None = None
        self._last_ts: int | None = None
        self._next_sample_ts: int | None = None
        self._finished = False
        self.gate_diagnostics = GateDiagnostics()
        self.stats = ProcessingStats()
        self.metrics = Metrics()
        self._interaction_counter: Counter[str] = Counter()

    # --- Public API ------------------------------------------------------------------

    @property
    def input_run_id(self) -> str | None:
        return self._input_run_id

    def process(self, record: TrackedFrameRecord) -> EngineBatch:
        if self._finished:
            raise RuntimeError("the engine has finished; create a new one per run")
        self._check_record(record)
        ts = record.ts_ms
        out = EngineBatch()
        self._frame_obs = [o for o in record.tracks if o.observed]
        for obs in record.tracks:
            self._observe(obs, ts, out)
        self._frame_obs = []
        self._expire(ts, out)
        self._resolve_queue_by_time(out)
        self._update_queue_state(ts, out)
        self.stats.peak_active_tracks = max(self.stats.peak_active_tracks, len(self._tracks))
        return out

    def finish(self) -> EngineBatch:
        """Close every open track and session as `recording_ended`."""
        out = EngineBatch()
        if self._finished:
            return out
        self._finished = True
        if self._last_ts is None:
            return out
        for track in list(self._tracks.values()):
            self._close_track(track, self._last_ts, "recording_ended", out)
        self._tracks.clear()
        self._update_queue_state(self._last_ts, out, force_sample=True)
        return out

    def view(self) -> EngineView:
        ts = self._last_ts or 0
        tracks: dict[str, TrackView] = {}
        for track in self._tracks.values():
            if not track.confirmed or track.last_obs_ts != ts:
                continue
            session = track.session
            zones = (
                tuple(v.zone.config.zone_id for v in session.visits if v.present) if session else ()
            )
            queue = None
            at_counter = False
            if session:
                for v in session.visits:
                    if v.present and v.zone.config.kind == "queue":
                        queue = "waiting" if v.waiting else "candidate"
                    if v.present and v.zone.config.kind == "counter" and v.qualified:
                        at_counter = True
            if session is None:
                state = "outside" if track.outside else "no_session"
            elif session.entry is not None:
                state = "entered"
            else:
                state = session.origin
            reliability: Reliability = "reliable" if track.last_reliable_ts == ts else "occluded"
            tracks[track.track_id] = TrackView(
                track.track_id,
                session.session_id if session else None,
                state,
                reliability,
                zones,
                queue,
                at_counter,
                bool(session and session.counter_starts),
            )
        waiting = sum(self.metrics.queue_current_waiting.values())
        recent = tuple(c for c in self._recent_crossings if ts - c[0] <= 3000)
        return EngineView(
            ts, self.metrics.entries_counted, self.metrics.exits_counted, waiting, tracks, recent
        )

    # --- Input checks ----------------------------------------------------------------

    def _check_record(self, record: TrackedFrameRecord) -> None:
        if record.camera_id != self.camera_id:
            raise VisitorEventsInputError(
                f"record camera {record.camera_id!r} does not match configuration "
                f"camera {self.camera_id!r}"
            )
        if self._input_run_id is None:
            self._input_run_id = record.run_id
        elif record.run_id != self._input_run_id:
            raise VisitorEventsInputError(
                f"records of several tracking runs ({self._input_run_id!r}, {record.run_id!r})"
            )
        if self._last_ts is not None and record.ts_ms <= self._last_ts:
            raise VisitorEventsInputError(
                f"timestamps must strictly increase (frame {record.frame_index}: "
                f"{record.ts_ms} ms after {self._last_ts} ms); duplicate or unordered records"
            )
        cfg = self.config
        if cfg.frame_width is not None and (record.frame_width, record.frame_height) != (
            cfg.frame_width,
            cfg.frame_height,
        ):
            self.stats.frame_size_mismatches += 1
        stats = self.stats
        stats.records += 1
        if self._last_ts is not None:
            gap = record.ts_ms - self._last_ts
            stats.max_record_gap_ms = max(stats.max_record_gap_ms, gap)
            if gap > self._zt.max_gap_ms:
                stats.record_gaps_over_max_gap += 1
        if self._origin_ts is None:
            self._origin_ts = record.ts_ms
            self._next_sample_ts = record.ts_ms
            stats.first_ts_ms = record.ts_ms
        stats.last_ts_ms = record.ts_ms
        self._last_ts = record.ts_ms

    # --- Observations ----------------------------------------------------------------

    def _track(self, obs: TrackObservation, ts: int) -> _Track:
        track = self._tracks.get(obs.track_id)
        if track is None:
            track = _Track(
                obs.track_id,
                first_obs_ts=ts,
                last_obs_ts=ts,
                gates=[self._gate_tracker(g) for g in self._gates],
            )
            self._tracks[obs.track_id] = track
        return track

    def _gate_tracker(self, gate: GateConfig) -> GateTracker | RegionGateTracker:
        if self._crossing.mode == "regions":
            return RegionGateTracker(gate, self._crossing, self.gate_diagnostics)
        return GateTracker(gate, self._crossing, self.gate_diagnostics)

    def _observe(self, obs: TrackObservation, ts: int, out: EngineBatch) -> None:
        if not obs.observed:
            self.stats.predicted_ignored += 1
            return
        self.stats.observed_positions += 1
        track = self._track(obs, ts)
        track.last_obs_ts = ts
        if obs.status == "tentative" and not track.confirmed:
            if len(track.buffer) < self._st.max_tentative_buffer:
                track.buffer.append((ts, obs))
                self.stats.tentative_buffered += 1
            else:
                self.stats.tentative_overflow += 1
            return
        if not track.confirmed:
            track.confirmed = True
            self.stats.tracks_confirmed += 1
            buffered, track.buffer = track.buffer, []
            for buffered_ts, buffered_obs in buffered:
                self.stats.tentative_promoted += 1
                self._evidence(track, buffered_obs, buffered_ts, out)
        self.stats.confirmed_observations += 1
        self._evidence(track, obs, ts, out)

    def _reliability(self, track: _Track, obs: TrackObservation, ts: int) -> Reliability:
        box, edge = obs.bbox, self._edge
        if box.y_max >= 1.0 - edge or box.x_min <= edge or box.x_max >= 1.0 - edge:
            return "clipped"
        point = (obs.bottom_center.x, obs.bottom_center.y)
        if any(point_in_polygon(z.points, point) for z in self._occlusion):
            return "occluded"
        return self._height_check(track, box.height, ts)

    def _occluded_by_person(self, obs: TrackObservation) -> bool:
        limit = self._reliability_t.occluder_overlap
        if limit is None:
            return False
        box = obs.bbox
        area = box.width * box.height
        lower_top = box.y_min + box.height / 2.0
        for other in self._frame_obs:
            if other.track_id == obs.track_id:
                continue
            ob = other.bbox
            if ob.y_max <= box.y_max:
                continue  # the other person stands behind
            w = min(box.x_max, ob.x_max) - max(box.x_min, ob.x_min)
            h = min(box.y_max, ob.y_max) - max(lower_top, ob.y_min)
            if w > 0 and h > 0 and w * h >= limit * area / 2.0:
                return True
        return False

    def _height_check(self, track: _Track, height: float, ts: int) -> Reliability:
        limit = self._reliability_t.max_height_ratio
        reference = track.ref_height
        if reference is None or _ratio(height, reference) <= limit:
            track.ref_height = height
            track.unstable_since = None
            return "reliable"
        if track.unstable_since is None or _ratio(height, track.unstable_height) > limit:
            track.unstable_since, track.unstable_height = ts, height
            return "unstable"
        if ts - track.unstable_since >= self._reliability_t.unstable_reset_ms:
            # The new size persisted: accept it as the reference from now on.
            track.ref_height = height
            track.unstable_since = None
            return "reliable"
        return "unstable"

    def _evidence(self, track: _Track, obs: TrackObservation, ts: int, out: EngineBatch) -> None:
        session = track.session
        if session is not None:
            session.last_obs_ts = ts
        reliability = self._reliability(track, obs, ts)
        if reliability != "reliable":
            if reliability == "clipped":
                self.stats.unreliable_clipped += 1
            elif reliability == "occluded":
                self.stats.unreliable_occluded += 1
            else:
                self.stats.unreliable_unstable += 1
            if session is not None:
                for visit in session.visits:
                    if visit.present:
                        visit.unreliable += 1
            if reliability == "clipped" and self._accept_clipped:
                self._clipped_evidence(track, obs, ts, out)
            return
        point = (obs.bottom_center.x, obs.bottom_center.y)
        step_gap = 0 if track.last_reliable_ts is None else ts - track.last_reliable_ts
        speed = self._speed(track, point, ts, step_gap)

        decisions: list[GateDecision] = []
        if self._occluded_by_person(obs):
            # Doorway evidence only: zones, queue and density still use the point.
            self.stats.door_evidence_occluded += 1
        else:
            for gate in track.gates:
                decisions.extend(gate.update(point, ts, step_gap, obs.bbox.height))
        for decision in decisions:
            self._apply_decision(track, decision, out, closing=False)

        in_exterior = any(point_in_polygon(z.points, point) for z in self._exterior)
        if in_exterior:
            self.stats.exterior_observations += 1
        if track.session is None:
            if track.outside:
                self.stats.post_exit_observations += 1
            elif not in_exterior:
                self._open_session(track, self._start_origin(track), ts)
        session = track.session
        if session is not None:
            self._session_reliable(session, ts)
            self._update_zones(track, session, point, ts, speed, out)
        self._spatial(track, point, ts, step_gap, out)
        track.last_reliable_ts = ts

    def _clipped_evidence(
        self, track: _Track, obs: TrackObservation, ts: int, out: EngineBatch
    ) -> None:
        """Edge-truncated box: presence evidence for `accept_clipped` zones only."""
        point = (obs.bottom_center.x, obs.bottom_center.y)
        session = track.session
        in_accepting = any(point_in_polygon(z.points, point) for z in self._accept_clipped)
        if session is None:
            if not in_accepting or track.outside:
                return
            session = self._open_session(track, self._start_origin(track), ts)
        elif not in_accepting and not any(
            v.present and v.zone.config.accept_clipped for v in session.visits
        ):
            return
        self.stats.clipped_zone_evidence += 1
        self._session_reliable(session, ts)
        self._update_zones(track, session, point, ts, None, out, clipped=True)

    def _speed(self, track: _Track, point: Point, ts: int, step_gap: int) -> float | None:
        recent = track.recent
        if step_gap > self._zt.max_gap_ms:
            recent.clear()
        recent.append((ts, point))
        window = self._qt.speed_window_ms
        while len(recent) > 1 and recent[0][0] < ts - window:
            recent.popleft()
        span = recent[-1][0] - recent[0][0]
        if span * 2 < window:
            return None
        return distance(recent[0][1], recent[-1][1]) * 1000.0 / span

    # --- Sessions --------------------------------------------------------------------

    def _start_origin(self, track: _Track) -> SessionOrigin:
        assert self._origin_ts is not None
        if track.sessions_opened == 0 and (
            track.first_obs_ts - self._origin_ts <= self._st.start_grace_ms
        ):
            return "present_at_start"
        return "appeared"

    def _open_session(self, track: _Track, origin: SessionOrigin, ts: int) -> _Session:
        track.sessions_opened += 1
        first = track.first_obs_ts if track.sessions_opened == 1 else ts
        session = _Session(
            session_id=f"{track.track_id}.s{track.sessions_opened}",
            track_id=track.track_id,
            origin=origin,
            first_obs_ts=first,
            last_obs_ts=ts,
            visits=[_ZoneVisit(z) for z in self._business],
        )
        track.session = session
        return session

    def _session_reliable(self, session: _Session, ts: int) -> None:
        if session.last_reliable_ts is not None:
            gap = ts - session.last_reliable_ts
            session.max_reliable_gap = max(session.max_reliable_gap, gap)
            if gap <= self._zt.max_gap_ms:
                session.reliable_ms += gap
        session.last_reliable_ts = ts

    def _apply_decision(
        self, track: _Track, d: GateDecision, out: EngineBatch, *, closing: bool
    ) -> None:
        gate = next(g for g in self._gates if g.gate_id == d.gate_id)
        counted = gate.counting and d.confirmed
        session = track.session
        event_id: str | None = None
        if d.direction == "entry":
            if d.confirmed:
                if session is not None and session.has_inside_evidence:
                    self._close_session(track, session, "reentered", d.decided_ts_ms, out)
                    session = None
                if session is None and not closing:
                    session = self._open_session(track, "confirmed_entry", d.ts_ms)
                if session is not None:
                    session.origin = "confirmed_entry"
                    session.entry = (d.ts_ms, d.gate_id, gate.counting)
                    session.uncertain_exit_ts = None
                    if not gate.counting:
                        session.reasons.add("entry_gate_not_counting")
                track.outside = False
                if gate.counting:
                    self.metrics.entries_counted += 1
                    event_id = self._emit(out, "entered", track.track_id, d.ts_ms, d.gate_id)
                else:
                    self.metrics.entries_confirmed_uncounted_gate += 1
            else:
                self.metrics.uncertain_entries[d.reason or "unknown"] += 1
                if session is None and not closing:
                    session = self._open_session(track, "uncertain_entry", d.ts_ms)
                    track.outside = False
                elif session is not None and not session.has_inside_evidence:
                    session.origin = "uncertain_entry"
                if session is not None:
                    session.reasons.add("uncertain_entry")
        else:
            if d.confirmed:
                if gate.counting:
                    self.metrics.exits_counted += 1
                    event_id = self._emit(out, "exited", track.track_id, d.ts_ms, d.gate_id)
                else:
                    self.metrics.exits_confirmed_uncounted_gate += 1
                if session is not None:
                    session.exit = (d.ts_ms, d.gate_id, gate.counting)
                    if not gate.counting:
                        session.reasons.add("exit_gate_not_counting")
                    self._close_session(track, session, "confirmed_exit", d.decided_ts_ms, out)
                track.outside = True
            else:
                self.metrics.uncertain_exits[d.reason or "unknown"] += 1
                if session is not None:
                    session.uncertain_exit_ts = d.ts_ms
                    session.reasons.add("uncertain_exit")
        status = "confirmed" if d.confirmed else "uncertain"
        self._recent_crossings.append(
            (d.decided_ts_ms, d.gate_id, d.direction, status, track.track_id)
        )
        self.metrics.crossings_by_gate[f"{d.gate_id}:{d.direction}:{status}"] += 1
        out.crossings.append(
            GateCrossingRecord(
                run_id=self.run_id,
                camera_id=self.camera_id,
                track_id=track.track_id,
                session_id=session.session_id if session else None,
                gate_id=d.gate_id,
                direction=d.direction,
                status="confirmed" if d.confirmed else "uncertain",
                counted=counted,
                ts_ms=d.ts_ms,
                decided_ts_ms=d.decided_ts_ms,
                reason=d.reason,
                event_id=event_id,
            )
        )

    def _emit(
        self,
        out: EngineBatch,
        kind: Literal["entered", "exited", "cashier_visited", "track_lost"],
        track_id: str,
        ts: int,
        zone_id: str | None,
    ) -> str:
        event_id = make_visitor_event_id(
            run_id=self.run_id,
            camera_id=self.camera_id,
            track_id=track_id,
            event_type=kind,
            ts_ms=ts,
            zone_id=zone_id,
        )
        common = {
            "event_id": event_id,
            "run_id": self.run_id,
            "camera_id": self.camera_id,
            "ts_ms": ts,
            "track_id": track_id,
            "zone_id": zone_id,
        }
        event: VisitorDomainEvent
        if kind == "entered":
            event = EnteredEvent.model_validate(common)
        elif kind == "exited":
            event = ExitedEvent.model_validate(common)
        elif kind == "cashier_visited":
            event = CashierVisitedEvent.model_validate(common)
        else:
            event = TrackLostEvent.model_validate(common)
        out.events.append(event)
        return event_id

    def _close_track(self, track: _Track, ts: int, reason: SessionEnd, out: EngineBatch) -> None:
        if not track.confirmed:
            self.stats.tentative_discarded += len(track.buffer)
            return
        end_reason = "recording_ended" if reason == "recording_ended" else "track_ended"
        for gate in track.gates:
            for decision in gate.finish(track.last_obs_ts, f"{end_reason}_in_doorway"):
                self._apply_decision(track, decision, out, closing=True)
        self._flush_spatial(track, out)
        if track.session is not None:
            self._close_session(track, track.session, reason, ts, out)

    def _expire(self, ts: int, out: EngineBatch) -> None:
        limit = self._st.track_retention_ms
        expired = [t for t in self._tracks.values() if ts - t.last_obs_ts > limit]
        for track in expired:
            if track.confirmed:
                self.stats.tracks_closed_lost += 1
            self._close_track(track, ts, "track_lost", out)
            del self._tracks[track.track_id]

    def _close_session(
        self, track: _Track, session: _Session, end: SessionEnd, ts: int, out: EngineBatch
    ) -> None:
        zone_reason: ZoneEndReason = {
            "confirmed_exit": "session_exit",
            "track_lost": "track_lost",
            "recording_ended": "recording_ended",
        }.get(end, "session_closed")  # type: ignore[assignment]
        for visit in session.visits:
            if visit.state == "entering":
                self.stats.transient_zone_visits += 1
                visit.reset()
            elif visit.present:
                end_ts = visit.since if visit.state == "leaving" else visit.last_in
                self._close_visit(session, visit, end_ts, zone_reason, out)
        for pending in session.pending_queue:
            outcome: QueueOutcome = "left_queue_area" if end == "confirmed_exit" else "unknown"
            self._emit_queue(pending.record, outcome, out)
        session.pending_queue.clear()
        if end in ("track_lost", "recording_ended", "reentered") and (
            session.uncertain_exit_ts is not None
        ):
            end = "uncertain_exit"
        if track.session is session:
            track.session = None
        out.sessions.append(self._session_record(session, end, out))

    def _session_record(self, s: _Session, end: SessionEnd, out: EngineBatch) -> SessionRecord:
        complete = bool(s.entry and s.exit and s.entry[2] and s.exit[2] and end == "confirmed_exit")
        span = max(0, s.last_obs_ts - s.first_obs_ts)
        trailing_gap = 0 if s.last_reliable_ts is None else s.last_obs_ts - s.last_reliable_ts
        max_gap = max(s.max_reliable_gap, trailing_gap)
        coverage = 1.0 if span == 0 else min(1.0, s.reliable_ms / span)
        sufficient = coverage >= self._st.min_observed_coverage and (
            max_gap <= self._st.max_unobserved_gap_ms
        )
        reasons = set(s.reasons)
        if s.origin == "present_at_start":
            reasons.add("present_at_start")
        if s.entry is None:
            reasons.add("no_entry_observed")
        if end != "confirmed_exit":
            reasons.add("no_exit_observed")
        if end in ("track_lost", "recording_ended"):
            reasons.add(end)
        if not sufficient:
            reasons.add("insufficient_observation")
        counter = bool(s.counter_starts)
        visit_outcome: VisitOutcome | None = None
        unserved = False
        visit_ms = None
        m = self.metrics
        m.sessions_by_origin[s.origin] += 1
        m.sessions_by_end[end] += 1
        if counter:
            m.sessions_with_counter += 1
        if complete:
            assert s.entry is not None
            assert s.exit is not None
            visit_ms = max(0, s.exit[0] - s.entry[0])
            m.completed_visits += 1
            m.visit_durations_ms.append(visit_ms)
            if counter:
                m.completed_with_counter += 1
                visit_outcome = "counter_interaction_observed"
            else:
                m.completed_without_counter += 1
            if sufficient:
                m.completed_assessable += 1
                if counter:
                    m.completed_assessable_with_counter += 1
                else:
                    visit_outcome = "no_counter_interaction_observed"
                    unserved = True
                    m.potentially_unserved.append(s.session_id)
            elif not counter:
                visit_outcome = "not_assessable"
        else:
            m.incomplete_sessions += 1
        if end == "track_lost" and s.entry is not None and s.entry[2]:
            self._emit(out, "track_lost", s.track_id, s.last_obs_ts, None)
        history = tuple(
            ZoneVisitRef(
                zone_id=str(h[0]),
                kind=str(h[1]),
                start_ts_ms=int(str(h[2])),
                end_ts_ms=None if h[3] is None else int(str(h[3])),
            )
            for h in s.history
        )
        return SessionRecord(
            run_id=self.run_id,
            camera_id=self.camera_id,
            session_id=s.session_id,
            track_id=s.track_id,
            origin=s.origin,
            end=end,
            first_observed_ts_ms=s.first_obs_ts,
            last_observed_ts_ms=s.last_obs_ts,
            observed_duration_ms=span,
            entry_ts_ms=s.entry[0] if s.entry else None,
            entry_gate_id=s.entry[1] if s.entry else None,
            entry_counted=bool(s.entry and s.entry[2]),
            exit_ts_ms=s.exit[0] if s.exit else None,
            exit_gate_id=s.exit[1] if s.exit else None,
            exit_counted=bool(s.exit and s.exit[2]),
            complete=complete,
            visit_duration_ms=visit_ms,
            counter_interaction=counter,
            queue_interaction=s.queue_status,
            coffee_interaction=s.coffee,
            seating_interaction=s.seating,
            zone_history=history,
            journey=_journey(s, end, history),
            reliable_coverage=round(coverage, 4),
            max_reliable_gap_ms=max_gap,
            observability="sufficient" if sufficient else "insufficient",
            visit_outcome=visit_outcome,
            potentially_unserved=unserved,
            uncertainty_reasons=tuple(sorted(reasons)),
        )

    # --- Zones -----------------------------------------------------------------------

    def _update_zones(
        self,
        track: _Track,
        session: _Session,
        point: Point,
        ts: int,
        speed: float | None,
        out: EngineBatch,
        *,
        clipped: bool = False,
    ) -> None:
        tolerance = self._zt.boundary_tolerance
        for visit in session.visits:
            if clipped and not visit.zone.config.accept_clipped:
                continue
            # Each visit measures gaps from its own last evaluation, so visits
            # fed by clipped evidence and visits fed only by reliable points
            # both bridge at most max_gap_ms.
            step_gap = ts - visit.last_eval if visit.state != "out" else 0
            visit.last_eval = ts
            if visit.state != "out" and step_gap > self._zt.max_gap_ms:
                if visit.state == "entering":
                    self.stats.transient_zone_visits += 1
                    visit.reset()
                else:
                    self.stats.zone_visits_ended_by_gap += 1
                    end_ts = visit.since if visit.state == "leaving" else visit.last_in
                    self._close_visit(session, visit, end_ts, "unobserved", out)
                visit.last_eval = ts
            zone = visit.zone
            inside = point_in_polygon(zone.points, point, boundary=tolerance)
            if visit.state == "out":
                if inside:
                    visit.samples = 1
                    if zone.enter_ms == 0:
                        self._start_visit(visit, ts, point)
                    else:
                        visit.state, visit.since = "entering", ts
                continue
            visit.samples += 1
            if visit.state == "entering":
                if not inside:
                    self.stats.transient_zone_visits += 1
                    visit.reset()
                    continue
                if ts - visit.since >= zone.enter_ms:
                    self._start_visit(visit, visit.since, point)
                    visit.last_in = ts
            elif visit.state == "in":
                visit.max_gap = max(visit.max_gap, step_gap)
                if inside:
                    visit.last_in = ts
                else:
                    visit.state, visit.since = "leaving", ts
            else:  # leaving
                visit.max_gap = max(visit.max_gap, step_gap)
                if inside:
                    visit.state, visit.last_in = "in", ts
                elif ts - visit.since >= zone.exit_ms:
                    self._close_visit(session, visit, visit.since, "left_zone", out)
                    continue
            if visit.present and zone.config.kind == "queue":
                if inside:
                    visit.last_point = point
                if inside and self._counter_ref is not None:
                    visit.last_dist = distance(point, self._counter_ref)
                linked = visit.anchored or not self._chain_enabled
                if (
                    speed is not None
                    and speed <= self._qt.max_wait_speed
                    and visit.state == "in"
                    and linked
                ):
                    visit.slow_ms += step_gap
                    if not visit.waiting and visit.slow_ms >= self._qt.min_slow_ms:
                        visit.waiting = True
                        session.queue_status = "waiting"
            if (
                visit.present
                and not visit.qualified
                and (visit.last_in - visit.start >= zone.min_dwell_ms)
            ):
                self._qualify(session, visit, out)

    def _start_visit(self, visit: _ZoneVisit, start: int, point: Point) -> None:
        visit.state, visit.start, visit.last_in = "in", start, start
        if visit.zone.config.kind == "queue" and self._counter_ref is not None:
            visit.start_dist = visit.last_dist = distance(point, self._counter_ref)

    def _qualify(self, session: _Session, visit: _ZoneVisit, out: EngineBatch) -> None:
        visit.qualified = True
        zone = visit.zone.config
        visit.history_index = len(session.history)
        session.history.append([zone.zone_id, zone.kind, visit.start, None])
        if session.uncertain_exit_ts is not None and visit.start > session.uncertain_exit_ts:
            # Room activity after an uncertain exit: the person did not leave.
            session.uncertain_exit_ts = None
        if zone.kind == "counter":
            session.counter_starts.append(visit.start)
            self.metrics.counter_interactions += 1
            self._emit(out, "cashier_visited", session.track_id, visit.start, zone.zone_id)
            still_pending: list[_PendingQueue] = []
            for pending in session.pending_queue:
                if visit.start <= pending.deadline:
                    self._emit_queue(pending.record, "reached_service", out)
                else:
                    still_pending.append(pending)
            session.pending_queue = still_pending
        elif zone.kind == "queue" and session.queue_status is None:
            session.queue_status = "candidate"
        elif zone.kind == "coffee":
            session.coffee = True
        elif zone.kind in ("seating", "lounge"):
            session.seating = True

    def _close_visit(
        self,
        session: _Session,
        visit: _ZoneVisit,
        end_ts: int,
        reason: ZoneEndReason,
        out: EngineBatch,
    ) -> None:
        zone = visit.zone
        dwell = max(0, end_ts - visit.start)
        if not visit.qualified and dwell < zone.min_dwell_ms:
            self.stats.transient_zone_visits += 1
            visit.reset()
            return
        if not visit.qualified:
            self._qualify(session, visit, out)
        if visit.history_index is not None:
            session.history[visit.history_index][3] = end_ts
        kind = zone.config.kind
        self._interaction_counter[session.session_id] += 1
        seq = self._interaction_counter[session.session_id]
        is_queue = kind == "queue"
        progress = None
        if is_queue and visit.start_dist is not None and visit.last_dist is not None:
            progress = round(visit.start_dist - visit.last_dist, 5)
        record = ZoneInteractionRecord(
            run_id=self.run_id,
            camera_id=self.camera_id,
            interaction_id=f"{session.session_id}.z{seq}",
            session_id=session.session_id,
            track_id=session.track_id,
            zone_id=zone.config.zone_id,
            kind=kind,
            start_ts_ms=visit.start,
            end_ts_ms=max(end_ts, visit.start),
            dwell_ms=dwell,
            complete=reason == "left_zone",
            end_reason=reason,
            observed_samples=visit.samples,
            unreliable_samples=visit.unreliable,
            max_gap_ms=visit.max_gap,
            quality="good" if visit.unreliable == 0 else "degraded",
            queue_status=("waiting" if visit.waiting else "candidate") if is_queue else None,
            slow_ms=visit.slow_ms if is_queue else None,
            progress_toward_counter=progress,
        )
        start = visit.start
        visit.reset()
        m = self.metrics
        m.zone_interactions[kind] += 1
        m.zone_dwell_ms.setdefault(zone.config.zone_id, []).append(dwell)
        if not is_queue:
            out.interactions.append(record)
            return
        if any(c >= start for c in session.counter_starts):
            self._emit_queue(record, "reached_service", out)
        elif reason == "left_zone":
            deadline = end_ts + self._qt.service_link_ms
            session.pending_queue.append(_PendingQueue(end_ts, deadline, record))
        elif reason == "session_exit":
            self._emit_queue(record, "left_queue_area", out)
        else:
            self._emit_queue(record, "unknown", out)

    def _emit_queue(
        self, record: ZoneInteractionRecord, outcome: QueueOutcome, out: EngineBatch
    ) -> None:
        final = record.model_copy(update={"queue_outcome": outcome})
        out.interactions.append(final)
        status = final.queue_status or "candidate"
        self.metrics.queue_outcomes[f"{status}:{outcome}"] += 1
        if status == "waiting" and final.complete:
            self.metrics.queue_waits_ms.append(final.dwell_ms)

    def _resolve_queue_by_time(self, out: EngineBatch) -> None:
        for track in self._tracks.values():
            session = track.session
            if session is None or not session.pending_queue or session.last_reliable_ts is None:
                continue
            counter_pending = any(
                v.state != "out" and v.zone.config.kind == "counter" and not v.qualified
                for v in session.visits
            )
            still: list[_PendingQueue] = []
            for pending in session.pending_queue:
                if session.last_reliable_ts > pending.deadline and not counter_pending:
                    self._emit_queue(pending.record, "left_queue_area", out)
                else:
                    still.append(pending)
            session.pending_queue = still

    def _update_queue_state(self, ts: int, out: EngineBatch, *, force_sample: bool = False) -> None:
        if not self._queue_ids:
            return
        m = self.metrics
        dt = 0
        if self._last_queue_ts is not None:
            dt = min(ts - self._last_queue_ts, self._zt.max_gap_ms)
        self._last_queue_ts = ts
        for zone_id in self._queue_ids:
            members = [
                visit
                for track in self._tracks.values()
                if track.session is not None
                for visit in track.session.visits
                if visit.present and visit.zone.config.zone_id == zone_id
            ]
            self._link_chain(members)
            candidates = len(members)
            waiting = sum(
                1 for v in members if v.waiting and (v.anchored or not self._chain_enabled)
            )
            if dt > 0:
                m.queue_waiting_integral[zone_id] = (
                    m.queue_waiting_integral.get(zone_id, 0) + waiting * dt
                )
                m.queue_observed_ms[zone_id] = m.queue_observed_ms.get(zone_id, 0) + dt
            m.queue_current_waiting[zone_id] = waiting
            if waiting > m.queue_peak_waiting.get(zone_id, 0):
                m.queue_peak_waiting[zone_id] = waiting
                m.queue_peak_ts_ms[zone_id] = ts
            m.queue_peak_waiting.setdefault(zone_id, 0)
            if self._next_sample_ts is not None and (force_sample or ts >= self._next_sample_ts):
                out.queue_samples.append(
                    QueueSample(
                        run_id=self.run_id,
                        camera_id=self.camera_id,
                        zone_id=zone_id,
                        ts_ms=ts,
                        candidates=candidates,
                        waiting=waiting,
                    )
                )
        if self._next_sample_ts is not None and ts >= self._next_sample_ts:
            assert self._origin_ts is not None
            interval = self._qt.sample_interval_ms
            self._next_sample_ts = (
                self._origin_ts + ((ts - self._origin_ts) // interval + 1) * interval
            )

    def _link_chain(self, members: list[_ZoneVisit]) -> None:
        """Mark queue members connected to a counter zone directly or through others."""
        gap = self._qt.max_chain_gap
        if not self._chain_enabled or gap is None:
            return
        for visit in members:
            visit.anchored = visit.last_point is not None and any(
                point_in_polygon(poly, visit.last_point, boundary=gap)
                for poly in self._counter_polys
            )
        frontier = [v for v in members if v.anchored]
        while frontier:
            current = frontier.pop()
            assert current.last_point is not None
            for visit in members:
                if visit.anchored or visit.last_point is None:
                    continue
                if distance(visit.last_point, current.last_point) <= gap:
                    visit.anchored = True
                    frontier.append(visit)

    # --- Spatial ---------------------------------------------------------------------

    def _spatial(
        self, track: _Track, point: Point, ts: int, step_gap: int, out: EngineBatch
    ) -> None:
        assert self._origin_ts is not None
        t = self._spatial_t
        weight = 0
        if track.last_reliable_ts is not None and step_gap <= self._zt.max_gap_ms:
            weight = min(step_gap, t.max_weight_ms)
        index = (ts - self._origin_ts) // t.bin_ms
        session_id = track.session.session_id if track.session else None
        current = track.spatial
        if current is not None and (current.index != index or current.session_id != session_id):
            self._flush_spatial(track, out)
            current = None
        if current is None:
            current = track.spatial = _SpatialBin(session_id, index)
        current.sum_x += point[0]
        current.sum_y += point[1]
        current.samples += 1
        current.weight_ms += weight

    def _flush_spatial(self, track: _Track, out: EngineBatch) -> None:
        current, track.spatial = track.spatial, None
        if current is None or current.samples == 0:
            return
        assert self._origin_ts is not None
        x = min(1.0, max(0.0, current.sum_x / current.samples))
        y = min(1.0, max(0.0, current.sum_y / current.samples))
        start = self._origin_ts + current.index * self._spatial_t.bin_ms
        zones = tuple(
            z.config.zone_id for z in self._business if point_in_polygon(z.points, (x, y))
        )
        out.spatial.append(
            SpatialObservation(
                run_id=self.run_id,
                camera_id=self.camera_id,
                track_id=track.track_id,
                session_id=current.session_id,
                bin_start_ts_ms=start,
                bin_end_ts_ms=start + self._spatial_t.bin_ms,
                x=x,
                y=y,
                weight_ms=current.weight_ms,
                samples=current.samples,
                zones=zones,
            )
        )


def _ratio(a: float, b: float) -> float:
    return max(a / b, b / a) if a > 0 and b > 0 else math.inf


_ORIGIN_TOKEN = {
    "present_at_start": "present_at_start",
    "confirmed_entry": "entry",
    "uncertain_entry": "entry?",
    "appeared": "appeared",
}
_END_TOKEN = {
    "confirmed_exit": "exit",
    "uncertain_exit": "exit?",
    "track_lost": "lost",
    "recording_ended": "recording_ended",
    "reentered": "lost",
}


def _journey(session: _Session, end: str, history: tuple[ZoneVisitRef, ...]) -> str:
    tokens = [_ORIGIN_TOKEN[session.origin]]
    for ref in history:
        if tokens[-1] != ref.kind:
            tokens.append(ref.kind)
    tokens.append(_END_TOKEN.get(end, end))
    return ">".join(tokens)


def summarize_durations(values: list[int]) -> dict[str, float | int | None]:
    """Count, min, median, mean, p90 and max of millisecond durations."""
    if not values:
        return {
            "count": 0,
            "min_ms": None,
            "median_ms": None,
            "mean_ms": None,
            "p90_ms": None,
            "max_ms": None,
        }
    ordered = sorted(values)
    n = len(ordered)

    def quantile(q: float) -> float:
        position = (n - 1) * q
        low = math.floor(position)
        high = min(n - 1, low + 1)
        return ordered[low] + (ordered[high] - ordered[low]) * (position - low)

    return {
        "count": n,
        "min_ms": ordered[0],
        "median_ms": round(quantile(0.5), 1),
        "mean_ms": round(sum(ordered) / n, 1),
        "p90_ms": round(quantile(0.9), 1),
        "max_ms": ordered[-1],
    }
