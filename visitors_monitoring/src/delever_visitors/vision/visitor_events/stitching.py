"""Conservative tracklet stitching (experimental, Stage 4B.1).

Stage 4A tracker IDs fragment: the same person often receives a new ID after a
gap of a few hundred milliseconds (glass doorway, occlusion). This optional
layer links a tracklet that ended (A) to one that started shortly after (B)
when the evidence is unambiguous, and gives both one logical *journey ID*.

Rules (all must hold; nothing is forced, unmatched tracklets stay alone):

* only tracklets with at least one confirmed observation take part;
* `0 < gap <= max_gap_ms`: no temporal overlap, short gap only;
* box heights compatible (`max_height_ratio`);
* B's first floor point (or head point, whichever is closer: partial boxes
  move the floor point) lies within `max_dist_norm(gap)` person heights of A's
  last point extrapolated with A's recent velocity;
* implied speed physically plausible (`max_speed`);
* no reversal when both tracklets move (`min_direction_cos`);
* a change of side of a gate's threshold only inside that doorway;
* B's first box is not a duplicate of another live track, and A's last box is
  not a duplicate of a track that continues;
* strict one-to-one: a pair is accepted only if no competing candidate for A
  or for B scores within `ambiguity_margin`.

Predicted (Kalman) positions are never used. Original tracker IDs are kept in
the provenance file (`associations.jsonl`); the engine sees journey IDs.

An optional second rule links a tracklet that ended at the front of a queue
to one that started at the counter (`queue_to_counter`), with its own limits
and the same competition and duplicate checks.

This is offline over a finite recording; a live version would need a look-
ahead buffer of `max_gap_ms` plus the velocity window.
"""

import math
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel, ConfigDict

from delever_visitors.domain.observations import BoundingBox
from delever_visitors.domain.tracks import TrackedFrameRecord, TrackObservation
from delever_visitors.vision.visitor_events.config import CameraConfig, StitchingConfig
from delever_visitors.vision.visitor_events.geometry import (
    Point,
    distance,
    distance_to_segment,
    movement_crosses,
    point_in_polygon,
    signed_distance,
)

Rule = Literal["continuation", "queue_to_counter"]


@dataclass
class _Obs:
    ts: int
    box: BoundingBox
    bottom: Point
    head: Point
    reliable: bool


@dataclass
class Tracklet:
    track_id: str
    obs: list[_Obs] = field(default_factory=list)
    confirmed: bool = False

    @property
    def first(self) -> _Obs:
        return self.obs[0]

    @property
    def last(self) -> _Obs:
        return self.obs[-1]

    def reliable(self) -> list[_Obs]:
        return [o for o in self.obs if o.reliable] or self.obs

    def height(self, at_end: bool) -> float:
        sample = self.obs[-5:] if at_end else self.obs[:5]
        heights = sorted(o.box.height for o in sample)
        return heights[len(heights) // 2]

    def unstable(self, at_end: bool, window_ms: int, max_ratio: float) -> bool:
        """Box height changed by more than `max_ratio` within the edge window.

        A shrinking or growing box at a tracklet's end (start) means the box was
        sliding between people or being cut by an occluder: its position is not
        evidence for a continuation.
        """
        if at_end:
            edge_ts = self.last.ts
            window = [o for o in self.obs if o.ts >= edge_ts - window_ms]
        else:
            edge_ts = self.first.ts
            window = [o for o in self.obs if o.ts <= edge_ts + window_ms]
        heights = [o.box.height for o in window]
        if len(heights) < 2:
            return False
        return max(heights) / max(1e-6, min(heights)) > max_ratio

    def velocity(self, at_end: bool, window_ms: int) -> tuple[float, float] | None:
        points = self.reliable()
        if at_end:
            end = points[-1]
            window = [o for o in points if o.ts >= end.ts - window_ms]
            start = window[0]
        else:
            start = points[0]
            window = [o for o in points if o.ts <= start.ts + window_ms]
            end = window[-1]
        dt = (end.ts - start.ts) / 1000.0
        if dt < window_ms / 2000.0:
            return None
        return ((end.bottom[0] - start.bottom[0]) / dt, (end.bottom[1] - start.bottom[1]) / dt)


class Association(BaseModel):
    """One evaluated candidate link (accepted or rejected), for the debug artifact."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    record_type: Literal["tracklet_association"] = "tracklet_association"
    run_id: str
    camera_id: str
    from_track: str
    to_track: str
    rule: Rule
    decision: Literal["accepted", "rejected"]
    reason: str
    gap_ms: int
    a_last_ts_ms: int
    b_first_ts_ms: int
    distance_norm: float | None = None
    allowed_norm: float | None = None
    height_ratio: float | None = None
    implied_speed: float | None = None
    direction_cos: float | None = None
    journey_id: str | None = None


@dataclass
class StitchResult:
    records: list[TrackedFrameRecord]
    associations: list[Association]
    journeys: dict[str, list[str]]  # journey id -> ordered tracker IDs
    track_to_journey: dict[str, str]

    def summary(self) -> dict[str, object]:
        accepted = [a for a in self.associations if a.decision == "accepted"]
        reasons: dict[str, int] = defaultdict(int)
        for a in self.associations:
            if a.decision == "rejected":
                reasons[a.reason] += 1
        return {
            "candidates_evaluated": len(self.associations),
            "accepted": len(accepted),
            "accepted_by_rule": {
                rule: sum(1 for a in accepted if a.rule == rule)
                for rule in ("continuation", "queue_to_counter")
            },
            "rejected_by_reason": dict(sorted(reasons.items())),
            "multi_tracklet_journeys": sum(1 for v in self.journeys.values() if len(v) > 1),
            "longest_chain": max((len(v) for v in self.journeys.values()), default=0),
        }


def _iou(a: BoundingBox, b: BoundingBox) -> float:
    x0, y0 = max(a.x_min, b.x_min), max(a.y_min, b.y_min)
    x1, y1 = min(a.x_max, b.x_max), min(a.y_max, b.y_max)
    inter = max(0.0, x1 - x0) * max(0.0, y1 - y0)
    union = a.width * a.height + b.width * b.height - inter
    return inter / union if union > 0 else 0.0


def _tracklets(records: Sequence[TrackedFrameRecord], edge: float) -> dict[str, Tracklet]:
    tracklets: dict[str, Tracklet] = {}
    for record in records:
        for obs in record.tracks:
            if not obs.observed:
                continue
            t = tracklets.setdefault(obs.track_id, Tracklet(obs.track_id))
            t.confirmed = t.confirmed or obs.status == "confirmed"
            b = obs.bbox
            clipped = b.y_max >= 1.0 - edge or b.x_min <= edge or b.x_max >= 1.0 - edge
            t.obs.append(
                _Obs(
                    record.ts_ms,
                    b,
                    (obs.bottom_center.x, obs.bottom_center.y),
                    ((b.x_min + b.x_max) / 2.0, b.y_min),
                    not clipped,
                )
            )
    return {k: v for k, v in tracklets.items() if v.confirmed}


class _Evaluator:
    def __init__(
        self,
        config: CameraConfig,
        params: StitchingConfig,
        tracklets: dict[str, Tracklet],
        frames: dict[int, list[TrackObservation]],
    ) -> None:
        self.config = config
        self.p = params
        self.tracklets = tracklets
        self.frames = frames
        self.queue_polys = [z.points for z in config.zones if z.kind == "queue"]
        self.counter_polys = [z.points for z in config.zones if z.kind == "counter"]

    def _duplicate(self, track_id: str, ts: int, box: BoundingBox, *, continuing: bool) -> bool:
        for other in self.frames.get(ts, []):
            if other.track_id == track_id or not other.observed:
                continue
            if continuing:
                peer = self.tracklets.get(other.track_id)
                if peer is None or peer.last.ts <= ts:
                    continue
            if _iou(box, other.bbox) >= self.p.duplicate_iou:
                return True
        return False

    def _door_conflict(self, a: Point, b: Point) -> bool:
        """A side change across a door line is only plausible near that door.

        Only movements that pass through a gate's threshold (lengthened by
        `doorway_reach`) are checked; crossing the infinite extension of a door
        line elsewhere in the room is not a door passage.
        """
        h = self.config.thresholds.crossing.hysteresis
        reach = self.p.doorway_reach
        for gate in self.config.active_gates:
            seg = gate.threshold_segment
            sa = gate.inside_sign * signed_distance(seg, a)
            sb = gate.inside_sign * signed_distance(seg, b)
            if not ((sa > h and sb < -h) or (sa < -h and sb > h)):
                continue
            if not movement_crosses(seg, a, b, tolerance=reach):
                continue
            if distance_to_segment(seg, a) > reach or distance_to_segment(seg, b) > reach:
                return True
        return False

    def _hidden(self, track_id: str, ts: int, box: BoundingBox) -> bool:
        limit = self.p.max_hidden_fraction
        if limit is None:
            return False
        area = box.width * box.height
        for other in self.frames.get(ts, []):
            if other.track_id == track_id or not other.observed:
                continue
            ob = other.bbox
            w = min(box.x_max, ob.x_max) - max(box.x_min, ob.x_min)
            h = min(box.y_max, ob.y_max) - max(box.y_min, ob.y_min)
            if w > 0 and h > 0 and w * h >= limit * area:
                return True
        return False

    def _near_door(self, a: Point, b: Point) -> bool:
        reach = self.p.doorway_reach
        return any(
            distance_to_segment(g.threshold_segment, a) <= reach
            and distance_to_segment(g.threshold_segment, b) <= reach
            for g in self.config.active_gates
        )

    def in_queue_front(self, point: Point) -> bool:
        reach = self.p.qc_front_reach
        return any(point_in_polygon(q, point, boundary=0.01) for q in self.queue_polys) and any(
            point_in_polygon(c, point, boundary=reach) for c in self.counter_polys
        )

    def at_counter(self, point: Point) -> bool:
        return any(point_in_polygon(c, point, boundary=0.03) for c in self.counter_polys)

    def evaluate(
        self, a: Tracklet, b: Tracklet, rule: Rule
    ) -> tuple[float | None, dict[str, object]]:
        p = self.p
        gap = b.first.ts - a.last.ts
        info: dict[str, object] = {
            "gap_ms": gap,
            "a_last_ts_ms": a.last.ts,
            "b_first_ts_ms": b.first.ts,
        }
        max_gap = p.max_gap_ms if rule == "continuation" else p.qc_max_gap_ms
        if gap <= 0:
            return None, {**info, "reason": "temporal_overlap"}
        if gap > max_gap:
            return None, {**info, "reason": "gap_too_long"}
        ha, hb = a.height(at_end=True), b.height(at_end=False)
        ratio = max(ha, hb) / max(1e-6, min(ha, hb))
        info["height_ratio"] = round(ratio, 3)
        scale = (ha + hb) / 2.0
        a_end = a.reliable()[-1]
        b_start = b.reliable()[0]
        gap_s = gap / 1000.0
        va = a.velocity(at_end=True, window_ms=p.velocity_window_ms)
        vb = b.velocity(at_end=False, window_ms=p.velocity_window_ms)
        dx, dy = va if va is not None else (0.0, 0.0)
        speed_a = math.hypot(dx, dy)
        if speed_a > p.max_speed:
            dx, dy = dx * p.max_speed / speed_a, dy * p.max_speed / speed_a
        pred_bottom = (a_end.bottom[0] + dx * gap_s, a_end.bottom[1] + dy * gap_s)
        pred_head = (a_end.head[0] + dx * gap_s, a_end.head[1] + dy * gap_s)
        d_norm = (
            min(distance(pred_bottom, b_start.bottom), distance(pred_head, b_start.head)) / scale
        )
        info["distance_norm"] = round(d_norm, 3)
        implied = distance(a_end.bottom, b_start.bottom) / max(gap_s, 1e-3)
        head_implied = distance(a_end.head, b_start.head) / max(gap_s, 1e-3)
        implied = min(implied, head_implied)
        info["implied_speed"] = round(implied, 3)
        if rule == "continuation":
            allowed = p.max_dist_base + p.max_dist_per_s * gap_s
        else:
            allowed = p.qc_max_dist_norm
        info["allowed_norm"] = round(allowed, 3)
        if ratio > p.max_height_ratio:
            return None, {**info, "reason": "box_size_incompatible"}
        if a.unstable(True, p.velocity_window_ms, p.max_height_ratio):
            return None, {**info, "reason": "a_end_box_unstable"}
        if b.unstable(False, p.velocity_window_ms, p.max_height_ratio):
            return None, {**info, "reason": "b_start_box_unstable"}
        if d_norm > allowed:
            return None, {**info, "reason": "too_far_from_prediction"}
        if implied > p.max_speed:
            return None, {**info, "reason": "implausible_speed"}
        # Direction is unreliable when the two ends nearly coincide after a short
        # gap (a person turning or swaying); only then is a reversal tolerated.
        co_located = gap <= p.colocated_gap_ms and d_norm <= p.colocated_dist_norm
        if va is not None and vb is not None and not co_located:
            na, nb = math.hypot(*va), math.hypot(*vb)
            if na >= p.min_moving_speed and nb >= p.min_moving_speed:
                cos = (va[0] * vb[0] + va[1] * vb[1]) / (na * nb)
                info["direction_cos"] = round(cos, 3)
                if cos < p.min_direction_cos:
                    return None, {**info, "reason": "direction_reversal"}
        if (
            rule == "continuation"
            and p.scope == "doorways"
            and not self._near_door(a_end.bottom, b_start.bottom)
        ):
            return None, {**info, "reason": "outside_doorway_scope"}
        if self._door_conflict(a_end.bottom, b_start.bottom):
            return None, {**info, "reason": "side_change_outside_doorway"}
        if self._hidden(a.track_id, a.last.ts, a.last.box) or self._hidden(
            b.track_id, b.first.ts, b.first.box
        ):
            return None, {**info, "reason": "endpoint_hidden"}
        if self._duplicate(b.track_id, b.first.ts, b.first.box, continuing=False):
            return None, {**info, "reason": "b_duplicates_live_track"}
        if self._duplicate(a.track_id, a.last.ts, a.last.box, continuing=True):
            return None, {**info, "reason": "a_duplicates_continuing_track"}
        if rule == "queue_to_counter":
            if not self.in_queue_front(a_end.bottom):
                return None, {**info, "reason": "a_not_at_queue_front"}
            if not self.at_counter(b_start.bottom):
                return None, {**info, "reason": "b_not_at_counter"}
        return d_norm, info


def _link(
    evaluator: _Evaluator,
    candidates: Iterable[tuple[Tracklet, Tracklet]],
    rule: Rule,
    margin: float,
    run_id: str,
    camera_id: str,
    out: list[Association],
) -> list[tuple[str, str]]:
    scored: list[tuple[float, str, str, dict[str, object]]] = []
    for a, b in candidates:
        score, info = evaluator.evaluate(a, b, rule)
        if score is None:
            reason = str(info.pop("reason"))
            out.append(_association(run_id, camera_id, a, b, rule, "rejected", reason, info))
        else:
            scored.append((score, a.track_id, b.track_id, info))
    accepted: list[tuple[str, str]] = []
    used_a: set[str] = set()
    used_b: set[str] = set()
    for score, a_id, b_id, info in sorted(scored):
        a_t, b_t = evaluator.tracklets[a_id], evaluator.tracklets[b_id]
        competitors = [
            other
            for other, oa, ob, _ in scored
            if (oa == a_id) != (ob == b_id)  # shares exactly one end with this pair
        ]
        if a_id in used_a or b_id in used_b:
            reason = "lost_competition"
        elif any(other <= score + margin for other in competitors):
            reason = "ambiguous"
        else:
            used_a.add(a_id)
            used_b.add(b_id)
            accepted.append((a_id, b_id))
            out.append(
                _association(run_id, camera_id, a_t, b_t, rule, "accepted", "unique_best", info)
            )
            continue
        out.append(_association(run_id, camera_id, a_t, b_t, rule, "rejected", reason, info))
    return accepted


def _association(
    run_id: str,
    camera_id: str,
    a: Tracklet,
    b: Tracklet,
    rule: Rule,
    decision: Literal["accepted", "rejected"],
    reason: str,
    info: dict[str, object],
) -> Association:
    return Association.model_validate(
        {
            "run_id": run_id,
            "camera_id": camera_id,
            "from_track": a.track_id,
            "to_track": b.track_id,
            "rule": rule,
            "decision": decision,
            "reason": reason,
            **info,
        }
    )


def stitch(
    records: Sequence[TrackedFrameRecord],
    config: CameraConfig,
    params: StitchingConfig,
    *,
    run_id: str,
) -> StitchResult:
    """Link fragmented tracklets and relabel observations with journey IDs."""
    tracklets = _tracklets(records, params.edge_margin)
    frames: dict[int, list[TrackObservation]] = {r.ts_ms: list(r.tracks) for r in records}
    evaluator = _Evaluator(config, params, tracklets, frames)
    ordered = sorted(tracklets.values(), key=lambda t: (t.first.ts, t.track_id))
    candidates = [
        (a, b)
        for a in ordered
        for b in ordered
        if a is not b and 0 < b.first.ts - a.last.ts <= params.max_gap_ms
    ]
    associations: list[Association] = []
    camera = config.camera_id
    links = _link(
        evaluator, candidates, "continuation", params.ambiguity_margin, run_id, camera, associations
    )
    if params.queue_to_counter:
        has_next = {a for a, _ in links}
        has_prev = {b for _, b in links}
        qc = [
            (a, b)
            for a in ordered
            for b in ordered
            if a is not b
            and a.track_id not in has_next
            and b.track_id not in has_prev
            and 0 < b.first.ts - a.last.ts <= params.qc_max_gap_ms
            and evaluator.in_queue_front(a.reliable()[-1].bottom)
            and evaluator.at_counter(b.reliable()[0].bottom)
        ]
        links += _link(
            evaluator, qc, "queue_to_counter", params.ambiguity_margin, run_id, camera, associations
        )
    successor = dict(links)
    predecessor = {b: a for a, b in links}
    journeys: dict[str, list[str]] = {}
    track_to_journey: dict[str, str] = {}
    for t in ordered:
        if t.track_id in predecessor:
            continue
        chain = [t.track_id]
        while chain[-1] in successor:
            chain.append(successor[chain[-1]])
        if len(chain) > 1:
            journey = f"J{chain[0]}"
            journeys[journey] = chain
            for member in chain:
                track_to_journey[member] = journey
    associations = [
        a.model_copy(update={"journey_id": track_to_journey.get(a.from_track)})
        if a.decision == "accepted"
        else a
        for a in associations
    ]
    rewritten: list[TrackedFrameRecord] = []
    for record in records:
        if not any(o.track_id in track_to_journey for o in record.tracks):
            rewritten.append(record)
            continue
        tracks = tuple(
            o.model_copy(update={"track_id": track_to_journey[o.track_id]})
            if o.track_id in track_to_journey
            else o
            for o in record.tracks
        )
        ids = [o.track_id for o in tracks]
        if len(ids) != len(set(ids)):
            raise AssertionError("stitching produced two observations of one journey in a frame")
        rewritten.append(record.model_copy(update={"tracks": tracks}))
    return StitchResult(rewritten, associations, journeys, track_to_journey)
