"""Directional doorway crossings: a two-line state machine per track and gate.

Entry  = threshold crossed inward, then interior line crossed inward.
Exit   = interior line crossed outward, then threshold crossed outward.

Rules
-----
* Only reliable observed floor points of confirmed tracks are fed in (the
  engine filters predicted, clipped and occluded positions).
* A line *side* is taken only when the point is more than
  max(`hysteresis`, `hysteresis_box_fraction` x box height) away from the line
  (the box fraction is 0 by default); points inside the band never flip a side.
* A side flip is a crossing only when the movement from the last point on the
  old side to the new point passes through the *finite* line (lengthened by
  `endpoint_tolerance`); walking around the end of a line is not a crossing.
* The first position of a track only initialises the sides: track creation or
  disappearance never produces a crossing.
* Sequences that turn back (threshold in, threshold out) are aborted, not
  counted. Sequences slower than `max_completion_ms`, or bridging an
  observation gap longer than `max_step_gap_ms`, become *uncertain*.
* A track first seen inside the doorway (between the lines) that then walks in
  yields an uncertain entry candidate, never a confirmed entry.
* There is no global cooldown: every track has its own state, so several
  people may cross together.
"""

import math
from dataclasses import dataclass, field
from typing import Literal

from delever_visitors.vision.visitor_events.config import CrossingThresholds, GateConfig
from delever_visitors.vision.visitor_events.geometry import (
    Point,
    Segment,
    movement_crosses,
    point_in_polygon,
    signed_distance,
)

Direction = Literal["entry", "exit"]


@dataclass(frozen=True, slots=True)
class LineCrossing:
    inward: bool
    ts_ms: int
    # Largest observation gap between the last point on the old side and now.
    gap_ms: int


@dataclass(slots=True)
class LineSide:
    """Side of one finite line with hysteresis; reports crossings through the segment."""

    segment: Segment
    inside_sign: int
    hysteresis: float
    tolerance: float
    side: int = 0  # +1 inside, -1 outside, 0 not yet established
    ever_inside: bool = False
    anchor: Point | None = None
    gap_since_anchor_ms: int = 0

    def update(
        self, point: Point, ts_ms: int, step_gap_ms: int, band: float | None = None
    ) -> LineCrossing | None:
        hysteresis = self.hysteresis if band is None else max(self.hysteresis, band)
        distance = self.inside_sign * signed_distance(self.segment, point)
        if distance > hysteresis:
            new_side = 1
        elif distance < -hysteresis:
            new_side = -1
        else:
            # In the band: keep the side, remember the largest gap seen meanwhile.
            self.gap_since_anchor_ms = max(self.gap_since_anchor_ms, step_gap_ms)
            return None
        if new_side == 1:
            self.ever_inside = True
        if self.side == 0 or new_side == self.side or self.anchor is None:
            self.side = new_side
            self.anchor = point
            self.gap_since_anchor_ms = 0
            return None
        gap = max(self.gap_since_anchor_ms, step_gap_ms)
        crossed = movement_crosses(self.segment, self.anchor, point, tolerance=self.tolerance)
        self.side = new_side
        self.anchor = point
        self.gap_since_anchor_ms = 0
        if not crossed:
            return None
        return LineCrossing(inward=new_side == 1, ts_ms=ts_ms, gap_ms=gap)


@dataclass(frozen=True, slots=True)
class GateDecision:
    gate_id: str
    direction: Direction
    confirmed: bool
    ts_ms: int  # start of the sequence
    decided_ts_ms: int
    reason: str | None = None


@dataclass(slots=True)
class _Pending:
    direction: Direction
    ts_ms: int
    bridged: bool


@dataclass(slots=True)
class GateDiagnostics:
    entry_turned_back: int = 0
    exit_turned_back: int = 0
    timed_out: int = 0
    interior_only: int = 0
    threshold_only: int = 0


@dataclass(slots=True)
class GateTracker:
    """State of one track at one gate."""

    gate: GateConfig
    thresholds: CrossingThresholds
    diagnostics: GateDiagnostics
    threshold: LineSide = field(init=False)
    interior: LineSide = field(init=False)
    doorway: list[Point] = field(init=False)
    pending: _Pending | None = None
    stale: _Pending | None = None
    started_in_doorway: bool | None = None

    def __post_init__(self) -> None:
        sign = self.gate.inside_sign
        h, tol = self.thresholds.hysteresis, self.thresholds.endpoint_tolerance
        self.threshold = LineSide(self.gate.threshold_segment, sign, h, tol)
        self.interior = LineSide(self.gate.interior_segment, sign, h, tol)
        self.doorway = self.gate.doorway_polygon

    def _bridged(self, gap_ms: int) -> bool:
        return gap_ms > self.thresholds.max_step_gap_ms

    def update(
        self, point: Point, ts_ms: int, step_gap_ms: int, box_height: float = 0.0
    ) -> list[GateDecision]:
        if self.started_in_doorway is None:
            self.started_in_doorway = point_in_polygon(
                self.doorway, point, boundary=self.thresholds.hysteresis
            )
        if self.pending and ts_ms - self.pending.ts_ms > self.thresholds.max_completion_ms:
            self.stale, self.pending = self.pending, None
            self.diagnostics.timed_out += 1

        band = self.thresholds.hysteresis_box_fraction * box_height
        thr = self.threshold.update(point, ts_ms, step_gap_ms, band)
        inn = self.interior.update(point, ts_ms, step_gap_ms, band)
        decisions: list[GateDecision] = []

        if thr is not None and thr.inward:
            if self.pending and self.pending.direction == "exit":
                self.diagnostics.exit_turned_back += 1
            self.pending = _Pending("entry", ts_ms, self._bridged(thr.gap_ms))
            self.stale = None
        if inn is not None and not inn.inward:
            if self.pending and self.pending.direction == "entry":
                self.diagnostics.entry_turned_back += 1
            self.pending = _Pending("exit", ts_ms, self._bridged(inn.gap_ms))
            self.stale = None
        if inn is not None and inn.inward:
            decisions.extend(self._complete("entry", ts_ms, self._bridged(inn.gap_ms)))
        if thr is not None and not thr.inward:
            decisions.extend(self._complete("exit", ts_ms, self._bridged(thr.gap_ms)))
        return decisions

    def _complete(self, direction: Direction, ts_ms: int, long_gap: bool) -> list[GateDecision]:
        gate_id = self.gate.gate_id
        pending, stale = self.pending, self.stale
        if pending is not None and pending.direction == direction:
            self.pending = None
            bridged = pending.bridged or long_gap
            return [
                GateDecision(
                    gate_id,
                    direction,
                    confirmed=not bridged,
                    ts_ms=pending.ts_ms,
                    decided_ts_ms=ts_ms,
                    reason="observation_gap" if bridged else None,
                )
            ]
        if pending is not None:
            # The opposite sequence was under way: the person turned back.
            if pending.direction == "exit":
                self.diagnostics.exit_turned_back += 1
            else:
                self.diagnostics.entry_turned_back += 1
            self.pending = None
            return []
        if stale is not None and stale.direction == direction:
            self.stale = None
            return [GateDecision(gate_id, direction, False, stale.ts_ms, ts_ms, "slow_completion")]
        if direction == "entry":
            if self.started_in_doorway:
                self.started_in_doorway = False
                return [
                    GateDecision(gate_id, "entry", False, ts_ms, ts_ms, "first_seen_in_doorway")
                ]
            self.diagnostics.interior_only += 1
            return []
        # Threshold crossed outward without the interior line before it. Only a
        # track that was in the room (beyond the interior line) or that was first
        # seen in the doorway (once) yields a candidate; someone standing on the
        # threshold does not.
        if self.interior.ever_inside:
            return [GateDecision(gate_id, "exit", False, ts_ms, ts_ms, "no_interior_crossing")]
        if self.started_in_doorway:
            self.started_in_doorway = False
            return [GateDecision(gate_id, "exit", False, ts_ms, ts_ms, "first_seen_in_doorway")]
        self.diagnostics.threshold_only += 1
        return []

    def finish(self, ts_ms: int, reason: str) -> list[GateDecision]:
        """Track or recording ended: an unfinished sequence becomes an uncertain candidate."""
        pending, self.pending, self.stale = self.pending, None, None
        if pending is None:
            return []
        return [
            GateDecision(self.gate.gate_id, pending.direction, False, pending.ts_ms, ts_ms, reason)
        ]


Region = Literal["outside", "doorway", "inside", "beside", "band"]


@dataclass(slots=True)
class RegionGateTracker:
    """Experimental three-region doorway state machine (Stage 4B.1).

    Regions of a floor point relative to one gate (h = hysteresis):

    * ``outside``: beyond the threshold (by more than h) and within the door's
      lateral span (lengthened by ``lateral_margin``);
    * ``beside``: beyond the threshold line but outside that span (not via
      this door; holds the state);
    * ``doorway``: room side, inside the hull of threshold and interior line;
    * ``inside``: room side, anywhere else (also sideways along the glass);
    * ``band``: within h of the threshold line (holds the state).

    A region is taken after ``region_min_ms`` of continuous presence.

    * Exit: a stable outside stay of at least ``min_outside_ms`` that starts
      within ``max_completion_ms`` of the last stable ``inside`` region (the
      person came from the room, not from standing at the door). The event
      time is the first outside observation.
    * Entry: leaving a stable outside stay of at least ``min_outside_ms`` and
      reaching a stable ``inside`` region within ``max_completion_ms``
      without returning outside. A track first seen in the doorway or inside
      never produces an entry. (People pressed against a closed door hover
      between outside and doorway; neither rule fires for them.)
    * Returning before confirmation (U-turn, hovering) produces nothing.
    * Unfinished sequences become uncertain candidates at track end, and so
      does an exit whose outside stay ended with the track before
      ``min_outside_ms`` (outside visibility insufficient).
    """

    gate: GateConfig
    thresholds: CrossingThresholds
    diagnostics: GateDiagnostics
    doorway: list[Point] = field(init=False)
    stable: Region | None = None
    candidate: Region | None = None
    candidate_since: int = 0
    region_since: int = 0
    room_evidence: bool = False
    last_inside_ts: int | None = None
    pending_entry: _Pending | None = None
    exit_emitted: bool = False
    outside_from_room: bool = False
    last_ts: int = 0

    def __post_init__(self) -> None:
        self.doorway = self.gate.doorway_polygon

    def classify(self, point: Point) -> Region:
        seg = self.gate.threshold_segment
        h = self.thresholds.hysteresis
        s = self.gate.inside_sign * signed_distance(seg, point)
        (ax, ay), (bx, by) = seg
        length_sq = (bx - ax) ** 2 + (by - ay) ** 2
        t = ((point[0] - ax) * (bx - ax) + (point[1] - ay) * (by - ay)) / length_sq
        margin = self.thresholds.lateral_margin / math.sqrt(length_sq)
        in_span = -margin <= t <= 1.0 + margin
        if s < -h:
            return "outside" if in_span else "beside"
        if s <= h:
            return "band"
        if point_in_polygon(self.doorway, point, boundary=h):
            return "doorway"
        return "inside"

    def update(
        self, point: Point, ts_ms: int, step_gap_ms: int, box_height: float = 0.0
    ) -> list[GateDecision]:
        del box_height
        region = self.classify(point)
        self.last_ts = ts_ms
        decisions: list[GateDecision] = []
        if region in ("band", "beside") or region == self.stable:
            self.candidate = None
        elif region != self.candidate:
            self.candidate, self.candidate_since = region, ts_ms
        if self.stable is None and self.candidate is not None:
            # First stable region of the track: no transition, no event.
            if ts_ms - self.candidate_since >= self.thresholds.region_min_ms:
                self._enter(self.candidate, self.candidate_since, first=True)
        elif self.candidate is not None and (
            ts_ms - self.candidate_since >= self.thresholds.region_min_ms
        ):
            decisions.extend(self._transition(self.candidate, self.candidate_since, step_gap_ms))
        decisions.extend(self._timers(ts_ms))
        return decisions

    def _enter(self, region: Region, since: int, *, first: bool) -> None:
        del first
        if self.stable == "inside":
            self.last_inside_ts = since  # left the inside region now
        self.stable, self.region_since, self.candidate = region, since, None
        if region == "inside":
            self.room_evidence = True

    def _transition(self, new: Region, since: int, step_gap_ms: int) -> list[GateDecision]:
        old, old_since = self.stable, self.region_since
        out: list[GateDecision] = []
        long_gap = step_gap_ms > self.thresholds.max_step_gap_ms
        if old == "outside" and new in ("doorway", "inside"):
            if since - old_since >= self.thresholds.min_outside_ms:
                self.pending_entry = _Pending("entry", since, long_gap)
            else:
                self.diagnostics.entry_turned_back += 1  # brief outside excursion
        elif new == "outside":
            recent_inside = old == "inside" or (
                self.last_inside_ts is not None
                and since - self.last_inside_ts <= self.thresholds.max_completion_ms
            )
            self.outside_from_room = old in ("doorway", "inside") and recent_inside
            self.exit_emitted = False
            if self.pending_entry is not None:
                self.diagnostics.entry_turned_back += 1
                self.pending_entry = None
        self._enter(new, since, first=False)
        if new == "inside" and self.pending_entry is not None:
            out.append(self._confirm_entry(since))
        return out

    def _confirm_entry(self, ts_ms: int) -> GateDecision:
        pending = self.pending_entry
        assert pending is not None
        self.pending_entry = None
        reason = "observation_gap" if pending.bridged else None
        return GateDecision(
            self.gate.gate_id, "entry", not pending.bridged, pending.ts_ms, ts_ms, reason
        )

    def _timers(self, ts_ms: int) -> list[GateDecision]:
        out: list[GateDecision] = []
        t = self.thresholds
        if (
            self.stable == "outside"
            and self.outside_from_room
            and not self.exit_emitted
            and ts_ms - self.region_since >= t.min_outside_ms
        ):
            self.exit_emitted = True
            out.append(GateDecision(self.gate.gate_id, "exit", True, self.region_since, ts_ms))
        if (
            self.pending_entry is not None
            and ts_ms - self.pending_entry.ts_ms > t.max_completion_ms
        ):
            # Lingering in the doorway: not established inside, stays uncertain.
            out.append(
                GateDecision(
                    self.gate.gate_id,
                    "entry",
                    False,
                    self.pending_entry.ts_ms,
                    ts_ms,
                    "slow_completion",
                )
            )
            self.pending_entry = None
        return out

    def finish(self, ts_ms: int, reason: str) -> list[GateDecision]:
        out: list[GateDecision] = []
        gate_id = self.gate.gate_id
        if self.pending_entry is not None:
            out.append(
                GateDecision(gate_id, "entry", False, self.pending_entry.ts_ms, ts_ms, reason)
            )
            self.pending_entry = None
        if self.stable == "outside" and self.outside_from_room and not self.exit_emitted:
            out.append(
                GateDecision(
                    gate_id, "exit", False, self.region_since, ts_ms, "brief_outside_at_end"
                )
            )
            self.exit_emitted = True
        elif (
            self.candidate == "outside"
            and self.stable in ("doorway", "inside")
            and self.last_inside_ts is not None
        ):
            out.append(GateDecision(gate_id, "exit", False, self.candidate_since, ts_ms, reason))
        return out
