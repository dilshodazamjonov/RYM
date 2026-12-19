"""Validated per-camera configuration of the visitor-event engine.

One JSON file per camera (`config/cameras/visitor_events/<camera_id>.json`):

    {"schema_version": "1.0", "camera_id": "G421", "status": "draft",
     "geometry_source": "...", "gates": [...], "zones": [...], "thresholds": {...}}

Coordinates are normalised image coordinates with the origin at the top-left
corner (x right, y down, both in [0, 1]); points are `[x, y]` arrays.

A gate is a doorway with two lines:

* `threshold`: the physical door threshold;
* `interior`: a confirmation line a short distance inside the room.

The *inside* of a gate is the side of the threshold line on which the
interior line lies; it is derived, so the two lines alone define the
direction. Both endpoints of the interior line must lie strictly on the same
side of the threshold line.

Nothing in here is camera-specific: every coordinate and threshold comes
from the file. Thresholds are uncalibrated starting values (see
docs/visitor_events.md, "Thresholds").
"""

import json
from functools import cached_property
from pathlib import Path
from typing import Annotated, Final, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    Strict,
    StringConstraints,
    ValidationError,
    field_validator,
    model_validator,
)

from delever_visitors.domain.primitives import Identifier, NormalizedCoordinate
from delever_visitors.vision.visitor_events.errors import CameraConfigError
from delever_visitors.vision.visitor_events.geometry import (
    MIN_POLYGON_AREA,
    MIN_SEGMENT_LENGTH,
    Point,
    Segment,
    convex_hull,
    polygon_area,
    polygon_is_simple,
    segments_intersect,
    signed_distance,
)

CONFIG_SCHEMA_VERSION: Final = "1.0"

ZoneKind = Literal[
    "counter",  # customer side of the service counter (cashier interaction)
    "queue",  # candidate queue area (presence alone is not waiting)
    "coffee",  # coffee / pick-up station
    "seating",
    "lounge",
    "occlusion",  # floor contact unreliable here (e.g. a foreground sign)
    "exterior",  # outside the room (e.g. seen through glass); no sessions
    "other",
]
# Kinds that describe where people are (recorded as zone interactions).
BUSINESS_ZONE_KINDS: Final[frozenset[str]] = frozenset(
    {"counter", "queue", "coffee", "seating", "lounge", "other"}
)

Milliseconds = Annotated[int, Strict(), Field(ge=0, le=3_600_000)]
PositiveMilliseconds = Annotated[int, Strict(), Field(ge=1, le=3_600_000)]
Distance = Annotated[float, Field(ge=0.0, le=0.5, allow_inf_nan=False)]
Fraction01 = Annotated[float, Field(ge=0.0, le=1.0, allow_inf_nan=False)]
Speed = Annotated[float, Field(gt=0.0, le=10.0, allow_inf_nan=False)]
Text = Annotated[str, StringConstraints(min_length=1, max_length=500)]

CoordinatePair = tuple[NormalizedCoordinate, NormalizedCoordinate]


class _Strict(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class CrossingThresholds(_Strict):
    # A line side is only taken once the floor point is this far from the line
    # (normalised units): positions inside the band never flip a side.
    hysteresis: Distance = 0.006
    # Optional: the band is at least this fraction of the observed box height.
    # Disabled by default. Calibration evidence (docs/stage_4b_verification.md):
    # a false G420 crossing (person leaning on a closed door, 8.5 % of box
    # height past the door base) cannot be separated from real crossings by
    # band width (a real G421 return through the right door reached only
    # 5.6 %, a real G420 exit 9.9 %), so a wider band loses real crossings.
    hysteresis_box_fraction: Annotated[float, Field(ge=0.0, le=0.5, allow_inf_nan=False)] = 0.0
    # The threshold/interior segments are lengthened by this much at both ends
    # when testing whether a movement passed through them.
    endpoint_tolerance: Distance = 0.01
    # Threshold crossed -> interior crossed (or the reverse) must complete within
    # this time to be a confirmed entry/exit; slower sequences are uncertain.
    max_completion_ms: PositiveMilliseconds = 10_000
    # A line crossing whose evidence spans an observation gap longer than this
    # is uncertain (the movement in between was not seen).
    max_step_gap_ms: PositiveMilliseconds = 1_500
    # "two_line" (default, baseline): threshold then interior line.
    # "regions" (experimental): outside / doorway / inside regions per gate,
    # see crossings.RegionGateTracker.
    mode: Literal["two_line", "regions"] = "two_line"
    # Regions mode: a new region is taken after this much continuous presence.
    region_min_ms: PositiveMilliseconds = 300
    # Regions mode: an outside stay must last this long to support a crossing
    # (a brief excursion past a closed door is not a passage).
    min_outside_ms: PositiveMilliseconds = 1_000
    # Regions mode: the outside region extends this far beyond the door ends.
    lateral_margin: Distance = 0.02


class ZoneThresholds(_Strict):
    # Continuous presence needed before a zone visit starts (debounce).
    enter_ms: Milliseconds = 600
    # Continuous absence needed before a zone visit ends (hysteresis).
    exit_ms: Milliseconds = 1_000
    # Default dwell for a visit to qualify as an interaction (zone override).
    min_dwell_ms: Milliseconds = 2_000
    # Gaps between reliable observations up to this long are bridged; longer
    # gaps end open zone visits as incomplete (no dwell accumulates across them).
    max_gap_ms: PositiveMilliseconds = 1_500
    # A floor point within this distance of a polygon edge counts as inside.
    boundary_tolerance: Distance = 0.0


class QueueThresholds(_Strict):
    # Window over which recent speed is measured.
    speed_window_ms: PositiveMilliseconds = 1_500
    # At or below this speed (normalised units per second) a person is "slow".
    max_wait_speed: Speed = 0.04
    # Slow time inside the queue area needed to confirm waiting.
    min_slow_ms: PositiveMilliseconds = 5_000
    # After leaving the queue area, a counter interaction starting within this
    # time means the queue reached service.
    service_link_ms: Milliseconds = 5_000
    # Queue length samples are written on this recording-time grid.
    sample_interval_ms: PositiveMilliseconds = 1_000
    # A line is connected to the counter: slow time only counts while the person
    # is within this distance of a counter zone or of another linked queue member
    # (chain). Null disables the rule. G421 calibration: a man standing by the
    # entrance inside the broad queue polygon, 0.29 from the real line.
    max_chain_gap: Distance | None = 0.15


class SessionThresholds(_Strict):
    # Tracks first observed this close to the first record are present at start.
    start_grace_ms: Milliseconds = 1_000
    # Without any observation for this long a track is closed as lost. Keep it
    # above the tracker's lost_track_ms so recoveries are not split.
    track_retention_ms: PositiveMilliseconds = 5_000
    # A gap in reliable observations longer than this inside a visit could
    # hide a counter interaction: the visit's outcome is unreliable.
    max_unobserved_gap_ms: PositiveMilliseconds = 3_000
    # Minimum share of a visit covered by reliable observations.
    min_observed_coverage: Fraction01 = 0.6
    # At most this many tentative observations are kept per track until it is
    # confirmed (bounded state).
    max_tentative_buffer: Annotated[int, Strict(), Field(ge=0, le=1000)] = 30


class ReliabilityThresholds(_Strict):
    # A box this close to the left, right or bottom image edge is truncated:
    # its bottom-centre is not a reliable floor contact.
    edge_margin: Distance = 0.004
    # Box height change (ratio, either direction) against the track's reference
    # height above which the box is "unstable": the detector switched between a
    # partial (upper-body) and a full box, so the bottom-centre jumped and is not
    # the floor contact. Gradual changes update the reference.
    max_height_ratio: Annotated[float, Field(gt=1.0, le=10.0, allow_inf_nan=False)] = 1.35
    # A new, consistent box height held this long becomes the new reference.
    unstable_reset_ms: PositiveMilliseconds = 1_500
    # Experimental (Stage 4B.1, default off): a box whose lower half is covered
    # to at least this fraction by a person standing in front (lower box
    # bottom) gives no *doorway* evidence: its bottom is the occluder's edge,
    # not the feet (G420 group pressed against the doors). Zones, queue and
    # density still use the point (people in a line overlap normally).
    occluder_overlap: Fraction01 | None = None


class SpatialThresholds(_Strict):
    # Spatial observations are aggregated per track into bins of this length.
    bin_ms: PositiveMilliseconds = 1_000
    # One observation represents at most this much time (frame-rate invariant
    # weighting; longer gaps are not attributed to any position).
    max_weight_ms: PositiveMilliseconds = 1_000


class Thresholds(_Strict):
    crossing: CrossingThresholds = CrossingThresholds()
    zones: ZoneThresholds = ZoneThresholds()
    queue: QueueThresholds = QueueThresholds()
    sessions: SessionThresholds = SessionThresholds()
    reliability: ReliabilityThresholds = ReliabilityThresholds()
    spatial: SpatialThresholds = SpatialThresholds()

    @model_validator(mode="after")
    def check_relations(self) -> Self:
        if self.zones.max_gap_ms > self.sessions.track_retention_ms:
            raise ValueError("zones.max_gap_ms must not exceed sessions.track_retention_ms")
        if self.crossing.max_step_gap_ms > self.sessions.track_retention_ms:
            raise ValueError("crossing.max_step_gap_ms must not exceed track_retention_ms")
        if self.spatial.max_weight_ms > self.zones.max_gap_ms:
            raise ValueError("spatial.max_weight_ms must not exceed zones.max_gap_ms")
        return self


def _as_point(pair: CoordinatePair) -> Point:
    return (float(pair[0]), float(pair[1]))


class StitchingConfig(_Strict):
    """Experimental tracklet stitching (see stitching.py). Absent = disabled."""

    max_gap_ms: Annotated[int, Field(ge=1, le=10_000)] = 1_000
    velocity_window_ms: Annotated[int, Field(ge=100, le=5_000)] = 1_000
    max_height_ratio: Annotated[float, Field(gt=1.0, le=5.0)] = 1.6
    # Allowed distance in person heights: base + per_second * gap.
    max_dist_base: Annotated[float, Field(gt=0.0, le=5.0)] = 0.4
    max_dist_per_s: Annotated[float, Field(ge=0.0, le=5.0)] = 0.4
    max_speed: Annotated[float, Field(gt=0.0, le=10.0)] = 1.2  # image units per second
    min_moving_speed: Annotated[float, Field(ge=0.0, le=1.0)] = 0.05
    min_direction_cos: Annotated[float, Field(ge=-1.0, le=1.0)] = -0.2
    colocated_gap_ms: Annotated[int, Field(ge=0, le=10_000)] = 300
    colocated_dist_norm: Annotated[float, Field(ge=0.0, le=5.0)] = 0.25
    duplicate_iou: Annotated[float, Field(gt=0.0, le=1.0)] = 0.5
    # Optional (default off): reject a link when an end box is covered to at
    # least this fraction of its own area by another person's box. At 0.5 it
    # removed a probable wrong link but also a correct door link (a woman
    # walking beside a man), so it is not enabled in the recommended setup.
    max_hidden_fraction: Annotated[float, Field(gt=0.0, le=1.0)] | None = None
    ambiguity_margin: Annotated[float, Field(ge=0.0, le=5.0)] = 0.15
    doorway_reach: Annotated[float, Field(ge=0.0, le=0.5)] = 0.12
    edge_margin: Annotated[float, Field(ge=0.0, le=0.1)] = 0.004
    # "doorways": only link tracklets whose junction lies within `doorway_reach`
    # of an active gate's threshold (Stage 4B.1 review: links in crowded seating
    # areas were wrong in 4 of 11 cases). "anywhere": no spatial restriction.
    scope: Literal["doorways", "anywhere"] = "doorways"
    # Queue front -> counter rule (disabled unless true).
    queue_to_counter: bool = False
    qc_max_gap_ms: Annotated[int, Field(ge=1, le=10_000)] = 3_000
    qc_max_dist_norm: Annotated[float, Field(gt=0.0, le=5.0)] = 1.2
    qc_front_reach: Annotated[float, Field(ge=0.0, le=0.5)] = 0.15


class GateConfig(_Strict):
    gate_id: Identifier
    label: Text | None = None
    threshold: tuple[CoordinatePair, CoordinatePair]
    interior: tuple[CoordinatePair, CoordinatePair]
    # Evaluated at all (crossings recorded). Disabled gates are ignored.
    enabled: bool = True
    # Crossings of this gate count in visitor totals and produce entered/exited
    # events. Keep False until the gate's behaviour has been verified.
    counting: bool = False
    note: Text | None = None

    @property
    def threshold_segment(self) -> Segment:
        return (_as_point(self.threshold[0]), _as_point(self.threshold[1]))

    @property
    def interior_segment(self) -> Segment:
        return (_as_point(self.interior[0]), _as_point(self.interior[1]))

    @model_validator(mode="after")
    def check_lines(self) -> Self:
        for name, segment in (
            ("threshold", self.threshold_segment),
            ("interior", self.interior_segment),
        ):
            a, b = segment
            if ((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2) ** 0.5 < MIN_SEGMENT_LENGTH:
                raise ValueError(f"gate {self.gate_id}: {name} line is degenerate")
        if segments_intersect(self.threshold_segment, self.interior_segment):
            raise ValueError(f"gate {self.gate_id}: threshold and interior lines intersect")
        d1 = signed_distance(self.threshold_segment, self.interior_segment[0])
        d2 = signed_distance(self.threshold_segment, self.interior_segment[1])
        if d1 == 0 or d2 == 0 or (d1 > 0) != (d2 > 0):
            raise ValueError(
                f"gate {self.gate_id}: the interior line must lie entirely on one side "
                "of the threshold line (that side is the inside)"
            )
        return self

    @property
    def inside_sign(self) -> int:
        """+1 when the inside is the positive side of the directed threshold line."""
        return 1 if signed_distance(self.threshold_segment, self.interior_segment[0]) > 0 else -1

    @property
    def doorway_polygon(self) -> list[Point]:
        """Convex hull of both lines: the area between threshold and interior line."""
        return convex_hull([*self.threshold_segment, *self.interior_segment])


class ZoneConfig(_Strict):
    zone_id: Identifier
    kind: ZoneKind
    label: Text | None = None
    polygon: tuple[CoordinatePair, ...]
    # Per-zone overrides of ZoneThresholds.
    enter_ms: Milliseconds | None = None
    exit_ms: Milliseconds | None = None
    min_dwell_ms: Milliseconds | None = None
    # Boxes truncated at the image edge whose bottom-centre falls in this zone
    # count as presence evidence for this zone only (never for crossings, other
    # zones or density). For zones along the image border, such as a counter at
    # the bottom edge where customers' feet are out of frame.
    accept_clipped: bool = False
    note: Text | None = None

    @property
    def points(self) -> list[Point]:
        return [_as_point(p) for p in self.polygon]

    @model_validator(mode="after")
    def check_polygon(self) -> Self:
        points = self.points
        if len(points) < 3:
            raise ValueError(f"zone {self.zone_id}: a polygon needs at least 3 points")
        if len(set(points)) != len(points):
            raise ValueError(f"zone {self.zone_id}: polygon has repeated points")
        if polygon_area(points) < MIN_POLYGON_AREA:
            raise ValueError(f"zone {self.zone_id}: polygon has (near) zero area")
        if not polygon_is_simple(points):
            raise ValueError(f"zone {self.zone_id}: polygon edges intersect each other")
        return self


class CameraConfig(_Strict):
    schema_version: Literal["1.0"] = CONFIG_SCHEMA_VERSION
    camera_id: Identifier
    # "draft": geometry from visual review, not yet verified on recordings.
    status: Literal["draft", "verified"] = "draft"
    geometry_source: Text | None = None
    # Expected frame size of the tracking records, when known (checked).
    frame_width: Annotated[int, Strict(), Field(ge=1)] | None = None
    frame_height: Annotated[int, Strict(), Field(ge=1)] | None = None
    gates: tuple[GateConfig, ...] = ()
    zones: tuple[ZoneConfig, ...] = ()
    thresholds: Thresholds = Thresholds()
    # Experimental (Stage 4B.1): link fragmented tracklets before the engine.
    stitching: StitchingConfig | None = None
    notes: tuple[Text, ...] = ()

    @field_validator("gates")
    @classmethod
    def unique_gates(cls, gates: tuple[GateConfig, ...]) -> tuple[GateConfig, ...]:
        ids = [gate.gate_id for gate in gates]
        duplicates = sorted({i for i in ids if ids.count(i) > 1})
        if duplicates:
            raise ValueError(f"duplicate gate_id: {', '.join(duplicates)}")
        return gates

    @field_validator("zones")
    @classmethod
    def unique_zones(cls, zones: tuple[ZoneConfig, ...]) -> tuple[ZoneConfig, ...]:
        ids = [zone.zone_id for zone in zones]
        duplicates = sorted({i for i in ids if ids.count(i) > 1})
        if duplicates:
            raise ValueError(f"duplicate zone_id: {', '.join(duplicates)}")
        return zones

    @model_validator(mode="after")
    def check_namespace(self) -> Self:
        # Gate and zone IDs both appear as `zone_id` on events: one namespace.
        shared = {g.gate_id for g in self.gates} & {z.zone_id for z in self.zones}
        if shared:
            raise ValueError(f"IDs used for both a gate and a zone: {', '.join(sorted(shared))}")
        if (self.frame_width is None) != (self.frame_height is None):
            raise ValueError("frame_width and frame_height must be given together")
        for zone in self.zones:
            for name, value in (("enter_ms", zone.enter_ms), ("exit_ms", zone.exit_ms)):
                if value is not None and value > self.thresholds.sessions.track_retention_ms:
                    raise ValueError(f"zone {zone.zone_id}: {name} exceeds track_retention_ms")
        return self

    @cached_property
    def active_gates(self) -> tuple[GateConfig, ...]:
        return tuple(gate for gate in self.gates if gate.enabled)

    @cached_property
    def counting_gates(self) -> tuple[GateConfig, ...]:
        return tuple(gate for gate in self.active_gates if gate.counting)

    def zones_of(self, *kinds: str) -> tuple[ZoneConfig, ...]:
        return tuple(zone for zone in self.zones if zone.kind in kinds)

    def zone_enter_ms(self, zone: ZoneConfig) -> int:
        return self.thresholds.zones.enter_ms if zone.enter_ms is None else zone.enter_ms

    def zone_exit_ms(self, zone: ZoneConfig) -> int:
        return self.thresholds.zones.exit_ms if zone.exit_ms is None else zone.exit_ms

    def zone_min_dwell_ms(self, zone: ZoneConfig) -> int:
        return (
            self.thresholds.zones.min_dwell_ms if zone.min_dwell_ms is None else zone.min_dwell_ms
        )


def parse_camera_config(raw: str | bytes, *, source_name: str = "<config>") -> CameraConfig:
    """Validate a JSON document; errors name the source, never echo the whole file."""
    try:
        json.loads(raw)
    except json.JSONDecodeError as exc:
        raise CameraConfigError(
            f"{source_name}: not valid JSON ({exc.msg}, line {exc.lineno})"
        ) from exc
    try:
        return CameraConfig.model_validate_json(raw)
    except ValidationError as exc:
        details = "; ".join(
            f"{'.'.join(str(p) for p in error['loc']) or '<root>'}: {error['msg']}"
            for error in exc.errors(include_url=False)
        )
        raise CameraConfigError(f"{source_name}: invalid camera configuration: {details}") from exc


def load_camera_config(path: Path) -> CameraConfig:
    if not path.is_file():
        raise CameraConfigError(f"Camera configuration not found: {path}")
    return parse_camera_config(path.read_bytes(), source_name=str(path))
