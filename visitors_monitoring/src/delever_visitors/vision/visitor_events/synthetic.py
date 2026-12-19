"""Synthetic tracking records for tests and demonstrations (never real results).

A `Scene` holds piecewise-linear floor trajectories (bottom-centre points) per
track and renders valid Stage 4A `TrackedFrameRecord`s on any timestamp
grid, including irregular ones. Boxes are built upward from the floor point.
Output of this module must never be presented as an experiment on footage.
"""

import itertools
import random
from collections.abc import Sequence
from dataclasses import dataclass, field

from delever_visitors.domain.observations import BoundingBox
from delever_visitors.domain.tracks import TrackedFrameRecord, TrackObservation
from delever_visitors.vision.visitor_events.config import CameraConfig
from delever_visitors.vision.visitor_events.engine import EngineBatch, VisitorEventEngine

Waypoint = tuple[int, float, float]  # (ts_ms, x, y) of the floor point


@dataclass
class SyntheticTrack:
    track_id: str
    waypoints: list[Waypoint]
    box_width: float = 0.06
    box_height: float = 0.2
    # Times (inclusive ranges) without an observation (missed detections).
    gaps: list[tuple[int, int]] = field(default_factory=list)
    # Emit Kalman-like predicted positions during gaps (status "lost").
    predicted_in_gaps: bool = False
    # First observation is tentative unless it falls on the first record.
    starts_tentative: bool = True
    jitter: float = 0.0
    seed: int = 0
    # (start, end, height) ranges where the box height differs (e.g. partial box).
    height_overrides: list[tuple[int, int, float]] = field(default_factory=list)

    def position(self, ts: int) -> tuple[float, float] | None:
        points = self.waypoints
        if ts < points[0][0] or ts > points[-1][0]:
            return None
        for (t0, x0, y0), (t1, x1, y1) in itertools.pairwise(points):
            if t0 <= ts <= t1:
                f = 0.0 if t1 == t0 else (ts - t0) / (t1 - t0)
                return (x0 + (x1 - x0) * f, y0 + (y1 - y0) * f)
        return (points[-1][1], points[-1][2]) if len(points) == 1 or ts == points[-1][0] else None

    def in_gap(self, ts: int) -> bool:
        return any(a <= ts <= b for a, b in self.gaps)

    def height(self, ts: int) -> float:
        for a, b, h in self.height_overrides:
            if a <= ts <= b:
                return h
        return self.box_height


def _box(x: float, y: float, width: float, height: float) -> BoundingBox:
    x_min = max(0.0, x - width / 2)
    x_max = min(1.0, x + width / 2)
    y_max = min(1.0, max(y, 1e-3))
    y_min = max(0.0, y_max - height)
    if y_max - y_min <= 0:
        y_min = y_max - 1e-3
    return BoundingBox(x_min=x_min, y_min=y_min, x_max=x_max, y_max=y_max)


@dataclass
class Scene:
    camera_id: str = "SYN1"
    run_id: str = "synthetic_trk"
    frame_width: int = 1000
    frame_height: int = 1000
    tracks: list[SyntheticTrack] = field(default_factory=list)

    def add(self, track_id: str, waypoints: Sequence[Waypoint], **options: object) -> None:
        track = SyntheticTrack(track_id, list(waypoints))
        for key, value in options.items():
            if not hasattr(track, key):
                raise TypeError(f"unknown option {key}")
            setattr(track, key, value)
        self.tracks.append(track)

    def records(
        self,
        *,
        end_ms: int,
        step_ms: int = 100,
        start_ms: int = 0,
        timestamps: Sequence[int] | None = None,
    ) -> list[TrackedFrameRecord]:
        grid = (
            list(timestamps)
            if timestamps is not None
            else list(range(start_ms, end_ms + 1, step_ms))
        )
        state: dict[str, tuple[int, int, int, tuple[float, float]]] = {}
        rngs = {t.track_id: random.Random(t.seed) for t in self.tracks}
        out: list[TrackedFrameRecord] = []
        first_ts = grid[0] if grid else 0
        for index, ts in enumerate(grid):
            observations: list[TrackObservation] = []
            for track in self.tracks:
                position = track.position(ts)
                previous = state.get(track.track_id)
                if position is None:
                    continue
                if track.in_gap(ts):
                    if track.predicted_in_gaps and previous is not None:
                        first, last, count, _ = previous
                        observations.append(
                            TrackObservation.build(
                                track_id=track.track_id,
                                status="lost",
                                position_source="predicted",
                                bbox=_box(*position, track.box_width, track.height(ts)),
                                confidence=None,
                                ts_ms=ts,
                                first_observed_ts_ms=first,
                                last_observed_ts_ms=last,
                                observation_count=count,
                            )
                        )
                    continue
                x, y = position
                if track.jitter:
                    rng = rngs[track.track_id]
                    x += rng.uniform(-track.jitter, track.jitter)
                    y += rng.uniform(-track.jitter, track.jitter)
                first = previous[0] if previous else ts
                count = previous[2] + 1 if previous else 1
                tentative = previous is None and track.starts_tentative and ts != first_ts
                observations.append(
                    TrackObservation.build(
                        track_id=track.track_id,
                        status="tentative" if tentative else "confirmed",
                        position_source="observed",
                        bbox=_box(x, y, track.box_width, track.height(ts)),
                        confidence=0.9,
                        ts_ms=ts,
                        first_observed_ts_ms=first,
                        last_observed_ts_ms=ts,
                        observation_count=count,
                    )
                )
                state[track.track_id] = (first, ts, count, (x, y))
            observed = sum(1 for o in observations if o.observed)
            out.append(
                TrackedFrameRecord(
                    run_id=self.run_id,
                    camera_id=self.camera_id,
                    source_run_id=self.run_id,
                    frame_index=index,
                    ts_ms=ts,
                    ts_source="pts",
                    frame_width=self.frame_width,
                    frame_height=self.frame_height,
                    detection_count=observed,
                    tracks=tuple(observations),
                )
            )
        return out


def run_engine(
    config: CameraConfig, records: Sequence[TrackedFrameRecord], *, run_id: str = "syn_run"
) -> tuple[EngineBatch, VisitorEventEngine]:
    """Process records and return all outputs merged into one batch."""
    engine = VisitorEventEngine(config, run_id=run_id)
    merged = EngineBatch()
    for batch in [*(engine.process(r) for r in records), engine.finish()]:
        merged.events.extend(batch.events)
        merged.crossings.extend(batch.crossings)
        merged.sessions.extend(batch.sessions)
        merged.interactions.extend(batch.interactions)
        merged.spatial.extend(batch.spatial)
        merged.queue_samples.extend(batch.queue_samples)
    return merged, engine
