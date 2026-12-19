"""Plane geometry on normalised image coordinates (pure functions, no NumPy).

Convention (same as `domain.observations`): origin at the top-left corner of
the full frame, x grows to the right, y grows downwards, both in [0, 1].

Points are plain `(x, y)` tuples so this module stays dependency-free and
fast in the per-observation loop.
"""

import itertools
import math
from collections.abc import Sequence
from typing import Final

Point = tuple[float, float]
Segment = tuple[Point, Point]

# Below this length or area a line or polygon is considered degenerate.
MIN_SEGMENT_LENGTH: Final = 1e-3
MIN_POLYGON_AREA: Final = 1e-6
_EPS: Final = 1e-12


def cross(o: Point, a: Point, b: Point) -> float:
    """z component of (a - o) x (b - o); positive when o→a→b turns clockwise on screen."""
    return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])


def segment_length(segment: Segment) -> float:
    (ax, ay), (bx, by) = segment
    return math.hypot(bx - ax, by - ay)


def distance(a: Point, b: Point) -> float:
    return math.hypot(b[0] - a[0], b[1] - a[1])


def signed_distance(segment: Segment, point: Point) -> float:
    """Signed perpendicular distance of `point` to the infinite line through `segment`.

    The sign is that of `cross(a, b, point)`: which side of the directed line
    a→b the point lies on. Callers orient it (see `config.GateConfig`).
    """
    a, b = segment
    length = segment_length(segment)
    if length < _EPS:
        raise ValueError("signed_distance needs a non-degenerate segment")
    return cross(a, b, point) / length


def _orientation(o: Point, a: Point, b: Point) -> int:
    value = cross(o, a, b)
    if abs(value) <= _EPS:
        return 0
    return 1 if value > 0 else -1


def _on_segment(a: Point, b: Point, p: Point) -> bool:
    return (
        min(a[0], b[0]) - _EPS <= p[0] <= max(a[0], b[0]) + _EPS
        and min(a[1], b[1]) - _EPS <= p[1] <= max(a[1], b[1]) + _EPS
    )


def segments_intersect(first: Segment, second: Segment) -> bool:
    """True when two finite segments share at least one point (touching included)."""
    p1, p2 = first
    q1, q2 = second
    o1 = _orientation(p1, p2, q1)
    o2 = _orientation(p1, p2, q2)
    o3 = _orientation(q1, q2, p1)
    o4 = _orientation(q1, q2, p2)
    if o1 != o2 and o3 != o4:
        return True
    return (
        (o1 == 0 and _on_segment(p1, p2, q1))
        or (o2 == 0 and _on_segment(p1, p2, q2))
        or (o3 == 0 and _on_segment(q1, q2, p1))
        or (o4 == 0 and _on_segment(q1, q2, p2))
    )


def extend_segment(segment: Segment, amount: float) -> Segment:
    """The segment lengthened by `amount` at both ends (endpoint tolerance)."""
    (ax, ay), (bx, by) = segment
    length = segment_length(segment)
    if length < _EPS or amount == 0:
        return segment
    ux, uy = (bx - ax) / length, (by - ay) / length
    return ((ax - ux * amount, ay - uy * amount), (bx + ux * amount, by + uy * amount))


def movement_crosses(line: Segment, start: Point, end: Point, *, tolerance: float = 0.0) -> bool:
    """True when the movement start→end passes through the finite `line`.

    `tolerance` lengthens the line at both ends so that a path grazing an
    endpoint still counts; passing clearly beyond an endpoint does not.
    """
    return segments_intersect(extend_segment(line, tolerance), (start, end))


def polygon_area(polygon: Sequence[Point]) -> float:
    """Absolute area (shoelace formula)."""
    total = 0.0
    for (x1, y1), (x2, y2) in itertools.pairwise((*polygon, polygon[0])):
        total += x1 * y2 - x2 * y1
    return abs(total) / 2.0


def polygon_is_simple(polygon: Sequence[Point]) -> bool:
    """True when no two non-adjacent edges intersect (no self-intersection)."""
    count = len(polygon)
    edges = [(polygon[i], polygon[(i + 1) % count]) for i in range(count)]
    for i in range(count):
        for j in range(i + 1, count):
            adjacent = j == i + 1 or (i == 0 and j == count - 1)
            if adjacent:
                continue
            if segments_intersect(edges[i], edges[j]):
                return False
    return True


def distance_to_segment(segment: Segment, point: Point) -> float:
    (ax, ay), (bx, by) = segment
    px, py = point
    dx, dy = bx - ax, by - ay
    length_sq = dx * dx + dy * dy
    if length_sq < _EPS:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / length_sq))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def point_in_polygon(polygon: Sequence[Point], point: Point, *, boundary: float = 0.0) -> bool:
    """Even-odd point-in-polygon test.

    A point within `boundary` of an edge counts as inside, so a point exactly on
    the boundary is inside for any `boundary >= 0` (with floating-point
    tolerance). Use `boundary=0` for the plain test.
    """
    count = len(polygon)
    px, py = point
    for i in range(count):
        if distance_to_segment((polygon[i], polygon[(i + 1) % count]), point) <= max(
            boundary, 1e-9
        ):
            return True
    inside = False
    for i in range(count):
        x1, y1 = polygon[i]
        x2, y2 = polygon[(i + 1) % count]
        if (y1 > py) != (y2 > py):
            x_at = x1 + (py - y1) * (x2 - x1) / (y2 - y1)
            if px < x_at:
                inside = not inside
    return inside


def convex_hull(points: Sequence[Point]) -> list[Point]:
    """Convex hull (monotone chain), counter-clockwise in math orientation."""
    unique = sorted(set(points))
    if len(unique) <= 2:
        return unique
    lower: list[Point] = []
    for p in unique:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    upper: list[Point] = []
    for p in reversed(unique):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    return lower[:-1] + upper[:-1]


def centroid(polygon: Sequence[Point]) -> Point:
    """Vertex average (sufficient for reference points such as 'toward the counter')."""
    count = len(polygon)
    return (sum(p[0] for p in polygon) / count, sum(p[1] for p in polygon) / count)
