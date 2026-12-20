"""Per-table state machine with hysteresis, minimum durations, and unknown pausing.

States match the tasks.md integration agreement:
- `occupied`: guest(s) seated at the table
- `clear`: vacant and visibly clear
- `dirty`: vacant with dishes/trays/cups still visible
- `unknown`: camera dropout, occlusion, or low confidence (timers paused)

Events emitted:
- `table_state` on every confirmed state transition
- `cleaning_opened` once per dirty episode after `cleaning_alert_delay_ms` of observed dirty time
- `cleaning_resolved` after sustained visible clearing (`clear_confirm_ms`), with the same `incident_id`
- `review_needed` if a dirty table with an open incident is reoccupied before visible clearing
  (this ends the incident)
- `cleaning_dismissed` (contract 1.1) if dirty monitoring is switched off while an
  incident is open. This is not a cleaning and never emits `cleaning_resolved`.

Timing fields (contract 1.1): the occupied `table_state` carries `arrival_ms` (start
of the sustained seated presence that confirmed it), the dirty `table_state` after a
departure carries `departure_ms` (when the guests were last seen); every cleaning event carries
`dirty_since_ms` (the incident start); `cleaning_resolved` carries `clear_since_ms`
(start of the sustained clear interval it confirms).
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass

from delever_vision.config import StateMachineConfig
from delever_vision.events import (
    TableEvent,
    TableState,
    make_deterministic_event_id,
    make_deterministic_incident_id,
)


@dataclass(frozen=True)
class TableObservation:
    """Single timestamped CV observation for one table."""

    ts_ms: int
    frame_ok: bool = True
    occlusion_ratio: float = 0.0
    confidence: float = 1.0
    seated_person_present: bool = False
    person_in_table_area: bool = False
    items_present: bool = False
    snapshot_path: str | None = None


@dataclass
class OpenIncident:
    incident_id: str
    table_id: str
    dirty_started_ts_ms: int
    opened_ts_ms: int
    observed_dirty_ms: int = 0
    flagged_for_review: bool = False


class TableStateMachine:
    """Stateful smoother and incident generator for a single fixed table."""

    def __init__(
        self,
        run_id: str,
        camera_id: str,
        table_id: str,
        config: StateMachineConfig | None = None,
        initial_state: TableState = TableState.UNKNOWN,
    ) -> None:
        self.run_id = run_id
        self.camera_id = camera_id
        self.table_id = table_id
        self.cfg = config or StateMachineConfig()

        self.state: TableState = initial_state
        self.last_known_state: TableState | None = (
            None if initial_state == TableState.UNKNOWN else initial_state
        )
        self.last_ts_ms: int | None = None

        # Hysteretic vote windows
        self._seated_votes: deque[bool] = deque(maxlen=self.cfg.vote_window_size)
        self._items_votes: deque[bool] = deque(maxlen=self.cfg.vote_window_size)
        self._smooth_seated: bool = initial_state == TableState.OCCUPIED
        self._smooth_items: bool = initial_state == TableState.DIRTY

        # Visibility / unknown hysteresis timers (ms)
        self._unreliable_ms: int = 0
        self._reliable_ms: int = 0

        # Sustained duration accumulators (ms, paused during unknown)
        self._seated_ms: int = 0
        self._absence_ms: int = 0
        self._dirty_confirm_ms: int = 0
        self._clear_confirm_ms: int = 0
        self._observed_dirty_ms: int = 0
        self._dirty_started_ts_ms: int | None = None
        self._last_cleared_ts_ms: int | None = None
        self._visit_started_ts_ms: int | None = None
        self._unknown_total_ms: int = 0

        self.open_incident: OpenIncident | None = None
        self.events: list[TableEvent] = []

    def disable_dirty_status(
        self, ts_ms: int, *, reason: str = "dirty_monitoring_disabled"
    ) -> list[TableEvent]:
        """Switch dirty monitoring off for this table.

        An open incident is *dismissed* (`cleaning_dismissed`), never resolved: nobody
        cleaned the table and the camera verified nothing. A dirty table becomes
        `clear` with the same reason, meaning "no longer monitored for dirt", not
        "cleared".
        """
        self.cfg = self.cfg.model_copy(update={"enable_dirty_detection": False})
        emitted: list[TableEvent] = []
        if self.open_incident is not None:
            inc = self.open_incident
            emitted.append(
                self._emit(
                    ts_ms,
                    "cleaning_dismissed",
                    incident_id=inc.incident_id,
                    duration_ms=max(0, ts_ms - inc.dirty_started_ts_ms),
                    confidence=1.0,
                    reason=reason,
                    dirty_since_ms=inc.dirty_started_ts_ms,
                )
            )
            self.open_incident = None
        self._reset_dirty_tracking()
        self._smooth_items = False
        if self.state == TableState.DIRTY:
            self._last_cleared_ts_ms = ts_ms
            emitted.extend(
                self._transition(
                    TableState.CLEAR,
                    ts_ms,
                    confidence=1.0,
                    reason=reason,
                )
            )
        return emitted

    @property
    def unknown_total_ms(self) -> int:
        return self._unknown_total_ms

    @property
    def observed_dirty_ms(self) -> int:
        return self._observed_dirty_ms

    def _emit(
        self,
        ts_ms: int,
        event_type: str,
        *,
        state: TableState | None = None,
        prev_state: TableState | None = None,
        incident_id: str | None = None,
        duration_ms: int | None = None,
        confidence: float | None = None,
        reason: str | None = None,
        snapshot_path: str | None = None,
        departure_ms: int | None = None,
        dirty_since_ms: int | None = None,
        clear_since_ms: int | None = None,
        arrival_ms: int | None = None,
    ) -> TableEvent:
        detail = f"{state.value if state else ''}|{incident_id or ''}|{reason or ''}"
        event = TableEvent(
            run_id=self.run_id,
            event_id=make_deterministic_event_id(
                self.run_id,
                self.camera_id,
                self.table_id,
                event_type,
                ts_ms,
                detail=detail,
            ),
            ts_ms=ts_ms,
            camera_id=self.camera_id,
            type=event_type,  # type: ignore[arg-type]
            table_id=self.table_id,
            state=state,
            prev_state=prev_state,
            incident_id=incident_id,
            duration_ms=duration_ms,
            confidence=round(confidence, 3) if confidence is not None else None,
            reason=reason,
            snapshot_path=snapshot_path,
            departure_ms=departure_ms,
            dirty_since_ms=dirty_since_ms,
            clear_since_ms=clear_since_ms,
            arrival_ms=arrival_ms,
        )
        self.events.append(event)
        return event

    def _transition(
        self,
        new_state: TableState,
        ts_ms: int,
        *,
        confidence: float | None = None,
        reason: str | None = None,
        snapshot_path: str | None = None,
        departure_ms: int | None = None,
        arrival_ms: int | None = None,
    ) -> list[TableEvent]:
        if new_state == self.state:
            return []
        prev = self.state
        if prev != TableState.UNKNOWN:
            self.last_known_state = prev
        self.state = new_state
        if new_state != TableState.UNKNOWN:
            self.last_known_state = new_state
        ev = self._emit(
            ts_ms,
            "table_state",
            state=new_state,
            prev_state=prev,
            confidence=confidence,
            reason=reason,
            snapshot_path=snapshot_path,
            departure_ms=departure_ms,
            arrival_ms=arrival_ms,
        )
        return [ev]

    def _reset_vote_windows(self) -> None:
        self._seated_votes.clear()
        self._items_votes.clear()

    def _update_smoothed_signals(self, obs: TableObservation) -> None:
        self._seated_votes.append(obs.seated_person_present)
        self._items_votes.append(obs.items_present)

        n = len(self._seated_votes)
        enter_seated = min(self.cfg.seated_enter_votes, n)
        exit_seated = min(self.cfg.seated_exit_votes, max(0, n - 1))
        seated_sum = sum(self._seated_votes)
        if not self._smooth_seated and seated_sum >= enter_seated:
            self._smooth_seated = True
        elif self._smooth_seated and seated_sum <= exit_seated:
            self._smooth_seated = False

        enter_items = min(self.cfg.items_enter_votes, n)
        exit_items = min(self.cfg.items_exit_votes, max(0, n - 1))
        items_sum = sum(self._items_votes)
        if not self._smooth_items and items_sum >= enter_items:
            self._smooth_items = True
        elif self._smooth_items and items_sum <= exit_items:
            self._smooth_items = False

    def _is_unreliable_enter(self, obs: TableObservation) -> tuple[bool, str]:
        if not obs.frame_ok:
            return True, "camera_dropout"
        if obs.occlusion_ratio >= self.cfg.max_occlusion_enter_unknown:
            return True, "occlusion"
        if obs.confidence < self.cfg.min_confidence_enter_unknown:
            return True, "low_confidence"
        return False, ""

    def _is_reliable_exit(self, obs: TableObservation) -> bool:
        return (
            obs.frame_ok
            and obs.occlusion_ratio <= self.cfg.max_occlusion_exit_unknown
            and obs.confidence >= self.cfg.min_confidence_exit_unknown
        )

    def _reset_dirty_tracking(self) -> None:
        self._observed_dirty_ms = 0
        self._dirty_started_ts_ms = None
        self._dirty_confirm_ms = 0

    def update(self, obs: TableObservation) -> list[TableEvent]:
        """Process one timestamped observation and return newly emitted events."""
        emitted: list[TableEvent] = []

        if self.last_ts_ms is not None and obs.ts_ms < self.last_ts_ms:
            raise ValueError(
                f"Timestamps must be non-decreasing ({obs.ts_ms} < {self.last_ts_ms})"
            )

        dt = 0 if self.last_ts_ms is None else obs.ts_ms - self.last_ts_ms

        # 1. Detect timestamp-gap camera dropout before advancing any timers
        if self.last_ts_ms is not None and dt > self.cfg.max_frame_gap_ms:
            gap_start_ts = self.last_ts_ms + self.cfg.max_frame_gap_ms
            self._unknown_total_ms += dt
            self._reset_vote_windows()
            self._reliable_ms = 0
            self._unreliable_ms = self.cfg.unknown_enter_ms
            if self.state != TableState.UNKNOWN:
                emitted.extend(
                    self._transition(
                        TableState.UNKNOWN,
                        gap_start_ts,
                        confidence=0.0,
                        reason="camera_dropout",
                    )
                )
            # Do not count the blind gap duration against active timers
            dt = 0

        self.last_ts_ms = obs.ts_ms

        # 2. Immediate camera dropout (bad/missing frame)
        if not obs.frame_ok:
            self._unknown_total_ms += dt
            self._reset_vote_windows()
            self._reliable_ms = 0
            self._unreliable_ms = self.cfg.unknown_enter_ms
            if self.state != TableState.UNKNOWN:
                emitted.extend(
                    self._transition(
                        TableState.UNKNOWN,
                        obs.ts_ms,
                        confidence=obs.confidence,
                        reason="camera_dropout",
                    )
                )
            return emitted

        # 3. Handle occlusion / low-confidence hysteresis
        if self.state == TableState.UNKNOWN:
            self._unknown_total_ms += dt
            if self._is_reliable_exit(obs):
                self._reliable_ms += dt
                self._update_smoothed_signals(obs)
                if self._reliable_ms >= self.cfg.unknown_exit_ms:
                    self._unreliable_ms = 0
                    if self.last_known_state is not None:
                        emitted.extend(
                            self._transition(
                                self.last_known_state,
                                obs.ts_ms,
                                confidence=obs.confidence,
                                reason="visibility_restored",
                            )
                        )
                        # Sync smoothed booleans cleanly to current post-unknown evidence
                        self._smooth_seated = obs.seated_person_present
                        self._smooth_items = obs.items_present
                    else:
                        # Bootstrap initial known state
                        init_state = self._infer_bootstrap_state(obs)
                        if init_state == TableState.OCCUPIED:
                            self._visit_started_ts_ms = obs.ts_ms
                        elif init_state == TableState.DIRTY:
                            self._dirty_started_ts_ms = obs.ts_ms
                        emitted.extend(
                            self._transition(
                                init_state,
                                obs.ts_ms,
                                confidence=obs.confidence,
                                reason="initial_observation",
                            )
                        )
            else:
                self._reliable_ms = 0
                self._reset_vote_windows()
            return emitted

        # Currently in a known state: check if entering unknown
        unreliable, unreliability_reason = self._is_unreliable_enter(obs)
        if unreliable:
            self._unreliable_ms += dt
            if self._unreliable_ms >= self.cfg.unknown_enter_ms:
                self._reliable_ms = 0
                self._reset_vote_windows()
                emitted.extend(
                    self._transition(
                        TableState.UNKNOWN,
                        obs.ts_ms,
                        confidence=obs.confidence,
                        reason=unreliability_reason,
                    )
                )
            # Pause timers while view is unreliable
            return emitted
        else:
            self._unreliable_ms = 0

        # 4. Reliable observation in a known state -> update hysteretic votes
        self._update_smoothed_signals(obs)

        if self.state == TableState.CLEAR:
            emitted.extend(self._step_clear(obs, dt))
        elif self.state == TableState.OCCUPIED:
            emitted.extend(self._step_occupied(obs, dt))
        elif self.state == TableState.DIRTY:
            emitted.extend(self._step_dirty(obs, dt))

        return emitted

    def _infer_bootstrap_state(self, obs: TableObservation | None = None) -> TableState:
        if self._smooth_seated:
            return TableState.OCCUPIED
        conf_ok = obs is None or obs.confidence >= self.cfg.min_dirty_confidence
        if self.cfg.enable_dirty_detection and self._smooth_items and conf_ok:
            return TableState.DIRTY
        return TableState.CLEAR

    def _step_clear(self, obs: TableObservation, dt: int) -> list[TableEvent]:
        emitted: list[TableEvent] = []
        if self._smooth_seated:
            self._seated_ms += dt
            self._dirty_confirm_ms = 0
            if self._seated_ms >= self.cfg.occupied_enter_ms:
                self._seated_ms = 0
                self._absence_ms = 0
                self._visit_started_ts_ms = obs.ts_ms - self.cfg.occupied_enter_ms
                emitted.extend(
                    self._transition(
                        TableState.OCCUPIED,
                        obs.ts_ms,
                        confidence=obs.confidence,
                        reason="guests_seated",
                        arrival_ms=max(0, self._visit_started_ts_ms),
                    )
                )
        else:
            self._seated_ms = 0
            in_cooldown = (
                self._last_cleared_ts_ms is not None
                and (obs.ts_ms - self._last_cleared_ts_ms) < self.cfg.post_clear_cooldown_ms
            )
            # Edge case: items placed on a clear table without prior seated guests.
            # Requires stricter sustained duration + higher confidence to crush false positives.
            if (
                self.cfg.enable_dirty_detection
                and not in_cooldown
                and self._smooth_items
                and not obs.person_in_table_area
                and obs.confidence >= self.cfg.clear_to_dirty_min_confidence
            ):
                self._dirty_confirm_ms += dt
                req_ms = max(self.cfg.dirty_confirm_ms, self.cfg.clear_to_dirty_confirm_ms)
                if self._dirty_confirm_ms >= req_ms:
                    self._dirty_confirm_ms = 0
                    self._dirty_started_ts_ms = obs.ts_ms
                    self._observed_dirty_ms = 0
                    emitted.extend(
                        self._transition(
                            TableState.DIRTY,
                            obs.ts_ms,
                            confidence=obs.confidence,
                            reason="items_detected",
                            snapshot_path=obs.snapshot_path,
                        )
                    )
            else:
                self._dirty_confirm_ms = 0
        return emitted

    def _step_occupied(self, obs: TableObservation, dt: int) -> list[TableEvent]:
        emitted: list[TableEvent] = []
        if self._smooth_seated:
            # Guests are present (or returned within absence grace period)
            self._absence_ms = 0
            return emitted

        # No seated guest currently detected: accumulate absence grace timer
        self._absence_ms += dt
        if self._absence_ms < self.cfg.absence_grace_ms:
            return emitted

        # Absence grace period exceeded -> confirm departure
        departure_ts = obs.ts_ms - self._absence_ms
        self._absence_ms = 0
        self._visit_started_ts_ms = None

        if (
            self.cfg.enable_dirty_detection
            and self._smooth_items
            and obs.confidence >= self.cfg.min_dirty_confidence
        ):
            self._dirty_started_ts_ms = departure_ts
            # Credit observed absence time since departure toward cleaning delay
            self._observed_dirty_ms = obs.ts_ms - departure_ts
            self._clear_confirm_ms = 0
            self._seated_ms = 0
            emitted.extend(
                self._transition(
                    TableState.DIRTY,
                    obs.ts_ms,
                    confidence=obs.confidence,
                    reason="departure_with_items",
                    snapshot_path=obs.snapshot_path,
                    departure_ms=departure_ts,
                )
            )
            emitted.extend(self._maybe_open_incident(obs))
        else:
            self._reset_dirty_tracking()
            self._seated_ms = 0
            emitted.extend(
                self._transition(
                    TableState.CLEAR,
                    obs.ts_ms,
                    confidence=obs.confidence,
                    reason="departure_clear",
                )
            )
        return emitted

    def _step_dirty(self, obs: TableObservation, dt: int) -> list[TableEvent]:
        emitted: list[TableEvent] = []

        # Accumulate observed dirty time (paused whenever state was unknown)
        self._observed_dirty_ms += dt
        if self.open_incident is not None:
            self.open_incident.observed_dirty_ms += dt

        # Check if a dirty table has been visibly cleared and vacant
        if not self._smooth_items and not self._smooth_seated and not obs.person_in_table_area:
            self._clear_confirm_ms += dt
            self._seated_ms = 0
            if self._clear_confirm_ms >= self.cfg.clear_confirm_ms:
                clear_started_ts = obs.ts_ms - self._clear_confirm_ms
                self._clear_confirm_ms = 0
                if self.open_incident is not None:
                    inc = self.open_incident
                    total_delay_ms = max(0, clear_started_ts - inc.dirty_started_ts_ms)
                    emitted.append(
                        self._emit(
                            obs.ts_ms,
                            "cleaning_resolved",
                            incident_id=inc.incident_id,
                            duration_ms=total_delay_ms,
                            confidence=obs.confidence,
                            reason="sustained_clear_verified",
                            snapshot_path=obs.snapshot_path,
                            dirty_since_ms=inc.dirty_started_ts_ms,
                            clear_since_ms=clear_started_ts,
                        )
                    )
                    self.open_incident = None
                self._reset_dirty_tracking()
                self._last_cleared_ts_ms = obs.ts_ms
                emitted.extend(
                    self._transition(
                        TableState.CLEAR,
                        obs.ts_ms,
                        confidence=obs.confidence,
                        reason="table_cleared",
                        snapshot_path=obs.snapshot_path,
                    )
                )
                return emitted
            return emitted

        # Table not yet clear & vacant
        self._clear_confirm_ms = 0

        # Check if new guests actually sat down at an uncleared table
        if self._smooth_seated:
            self._seated_ms += dt
            if self._seated_ms >= self.cfg.reoccupy_dirty_confirm_ms:
                self._seated_ms = 0
                self._absence_ms = 0
                self._visit_started_ts_ms = obs.ts_ms - self.cfg.reoccupy_dirty_confirm_ms
                if self.open_incident is not None and not self.open_incident.flagged_for_review:
                    inc = self.open_incident
                    inc.flagged_for_review = True
                    emitted.append(
                        self._emit(
                            obs.ts_ms,
                            "review_needed",
                            incident_id=inc.incident_id,
                            duration_ms=max(0, obs.ts_ms - inc.dirty_started_ts_ms),
                            confidence=obs.confidence,
                            reason="reoccupied_before_clearing",
                            snapshot_path=obs.snapshot_path,
                            dirty_since_ms=inc.dirty_started_ts_ms,
                        )
                    )
                    self.open_incident = None
                self._reset_dirty_tracking()
                emitted.extend(
                    self._transition(
                        TableState.OCCUPIED,
                        obs.ts_ms,
                        confidence=obs.confidence,
                        reason="reoccupied_before_clearing",
                        arrival_ms=max(0, self._visit_started_ts_ms),
                    )
                )
                return emitted
        else:
            self._seated_ms = 0

        # Open at most ONE cleaning incident once observed dirty time crosses delay
        emitted.extend(self._maybe_open_incident(obs))
        return emitted

    def _maybe_open_incident(self, obs: TableObservation) -> list[TableEvent]:
        if self.open_incident is not None:
            return []
        if self._observed_dirty_ms < self.cfg.cleaning_alert_delay_ms:
            return []
        dirty_start = (
            self._dirty_started_ts_ms
            if self._dirty_started_ts_ms is not None
            else max(0, obs.ts_ms - self._observed_dirty_ms)
        )
        incident_id = make_deterministic_incident_id(
            self.run_id, self.camera_id, self.table_id, obs.ts_ms
        )
        self.open_incident = OpenIncident(
            incident_id=incident_id,
            table_id=self.table_id,
            dirty_started_ts_ms=dirty_start,
            opened_ts_ms=obs.ts_ms,
            observed_dirty_ms=self._observed_dirty_ms,
        )
        ev = self._emit(
            obs.ts_ms,
            "cleaning_opened",
            incident_id=incident_id,
            duration_ms=self._observed_dirty_ms,
            confidence=obs.confidence,
            reason="dirty_threshold_exceeded",
            snapshot_path=obs.snapshot_path,
            dirty_since_ms=dirty_start,
        )
        return [ev]
