"""Stage 4B geometry primitives and camera-configuration validation."""

import json
from pathlib import Path
from typing import Any

import pytest

from delever_visitors.vision.visitor_events.config import (
    CameraConfig,
    load_camera_config,
    parse_camera_config,
)
from delever_visitors.vision.visitor_events.errors import CameraConfigError
from delever_visitors.vision.visitor_events.geometry import (
    convex_hull,
    movement_crosses,
    point_in_polygon,
    polygon_area,
    polygon_is_simple,
    segments_intersect,
    signed_distance,
)

FIXTURE = Path(__file__).parents[1] / "fixtures" / "visitor_events" / "synthetic_camera.json"
SQUARE = [(0.2, 0.2), (0.6, 0.2), (0.6, 0.6), (0.2, 0.6)]


def base_config() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(FIXTURE.read_text(encoding="utf-8"))
    return data


# --- Polygons ----------------------------------------------------------------------------


def test_polygon_area_and_simplicity() -> None:
    assert polygon_area(SQUARE) == pytest.approx(0.16)
    assert polygon_is_simple(SQUARE)
    bow_tie = [(0.2, 0.2), (0.6, 0.6), (0.6, 0.2), (0.2, 0.6)]
    assert not polygon_is_simple(bow_tie)


@pytest.mark.parametrize(
    ("point", "inside"),
    [
        ((0.4, 0.4), True),  # interior
        ((0.1, 0.4), False),  # left of it
        ((0.4, 0.7), False),  # below it
        ((0.6, 0.4), True),  # exactly on the right edge
        ((0.2, 0.2), True),  # exactly on a vertex
        ((0.61, 0.4), False),
    ],
)
def test_point_in_polygon_inside_outside_boundary(point: tuple[float, float], inside: bool) -> None:
    assert point_in_polygon(SQUARE, point) is inside


def test_point_in_polygon_boundary_tolerance() -> None:
    assert not point_in_polygon(SQUARE, (0.605, 0.4))
    assert point_in_polygon(SQUARE, (0.605, 0.4), boundary=0.01)


def test_point_in_concave_polygon() -> None:
    l_shape = [(0.1, 0.1), (0.5, 0.1), (0.5, 0.3), (0.3, 0.3), (0.3, 0.5), (0.1, 0.5)]
    assert point_in_polygon(l_shape, (0.2, 0.4))
    assert not point_in_polygon(l_shape, (0.4, 0.4))  # in the notch


# --- Lines -------------------------------------------------------------------------------


def test_signed_distance_sign_follows_direction() -> None:
    line = ((0.0, 0.5), (1.0, 0.5))
    below = signed_distance(line, (0.5, 0.6))
    above = signed_distance(line, (0.5, 0.4))
    assert below == pytest.approx(0.1)
    assert above == pytest.approx(-0.1)
    reversed_line = ((1.0, 0.5), (0.0, 0.5))
    assert signed_distance(reversed_line, (0.5, 0.6)) == pytest.approx(-0.1)


@pytest.mark.parametrize(
    ("line", "start", "end", "crosses"),
    [
        (((0.4, 0.3), (0.6, 0.3)), (0.5, 0.2), (0.5, 0.4), True),  # horizontal line
        (((0.5, 0.2), (0.5, 0.6)), (0.4, 0.4), (0.6, 0.4), True),  # vertical line
        (((0.2, 0.2), (0.6, 0.6)), (0.2, 0.5), (0.5, 0.2), True),  # diagonal line
        (((0.4, 0.3), (0.6, 0.3)), (0.7, 0.2), (0.7, 0.4), False),  # beyond the endpoint
        (((0.4, 0.3), (0.6, 0.3)), (0.45, 0.2), (0.55, 0.25), False),  # stops short
        (((0.4, 0.3), (0.6, 0.3)), (0.42, 0.29), (0.58, 0.29), False),  # parallel
    ],
)
def test_finite_segment_crossing(
    line: tuple[tuple[float, float], tuple[float, float]],
    start: tuple[float, float],
    end: tuple[float, float],
    crosses: bool,
) -> None:
    assert movement_crosses(line, start, end) is crosses


def test_endpoint_tolerance_extends_the_line() -> None:
    line = ((0.4, 0.3), (0.6, 0.3))
    assert not movement_crosses(line, (0.605, 0.2), (0.605, 0.4))
    assert movement_crosses(line, (0.605, 0.2), (0.605, 0.4), tolerance=0.01)


def test_segments_touching_and_collinear() -> None:
    assert segments_intersect(((0, 0), (1, 0)), ((1, 0), (1, 1)))
    assert segments_intersect(((0, 0), (1, 0)), ((0.5, 0), (2, 0)))
    assert not segments_intersect(((0, 0), (1, 0)), ((1.1, 0), (2, 0)))


def test_convex_hull_of_doorway() -> None:
    hull = convex_hull([(0.4, 0.3), (0.6, 0.3), (0.4, 0.38), (0.6, 0.38)])
    assert len(hull) == 4
    assert polygon_area(hull) == pytest.approx(0.016)


# --- Camera configuration ----------------------------------------------------------------


def test_fixture_config_is_valid_and_derives_inside() -> None:
    config = load_camera_config(FIXTURE)
    door = config.gates[0]
    side = config.gates[1]
    assert config.camera_id == "SYN1"
    assert [g.gate_id for g in config.counting_gates] == ["door"]
    # Inside is below the door's threshold and left of the side door.
    assert door.inside_sign * signed_distance(door.threshold_segment, (0.5, 0.5)) > 0
    assert side.inside_sign * signed_distance(side.threshold_segment, (0.5, 0.5)) > 0


def test_reversed_threshold_direction_gives_same_inside() -> None:
    data = base_config()
    data["gates"][0]["threshold"] = [[0.60, 0.30], [0.40, 0.30]]
    config = CameraConfig.model_validate(data)
    door = config.gates[0]
    assert door.inside_sign * signed_distance(door.threshold_segment, (0.5, 0.5)) > 0


def _invalid(data: dict[str, Any], match: str) -> None:
    with pytest.raises(CameraConfigError, match=match):
        parse_camera_config(json.dumps(data), source_name="test.json")


def test_rejects_out_of_bounds_coordinate() -> None:
    data = base_config()
    data["zones"][0]["polygon"][0] = [1.2, 0.5]
    _invalid(data, "polygon")


def test_rejects_zero_area_polygon() -> None:
    data = base_config()
    data["zones"][0]["polygon"] = [[0.1, 0.1], [0.2, 0.2], [0.3, 0.3]]
    _invalid(data, "zero area")


def test_rejects_self_intersecting_polygon() -> None:
    data = base_config()
    # An asymmetric bow tie (a symmetric one has zero signed area).
    data["zones"][0]["polygon"] = [[0.2, 0.2], [0.6, 0.6], [0.6, 0.2], [0.3, 0.7]]
    _invalid(data, "intersect")


def test_rejects_too_few_points() -> None:
    data = base_config()
    data["zones"][0]["polygon"] = [[0.2, 0.2], [0.6, 0.6]]
    _invalid(data, "at least 3")


def test_rejects_degenerate_line() -> None:
    data = base_config()
    data["gates"][0]["threshold"] = [[0.5, 0.3], [0.5, 0.3]]
    _invalid(data, "degenerate")


def test_rejects_interior_line_straddling_threshold() -> None:
    data = base_config()
    data["gates"][0]["interior"] = [[0.65, 0.25], [0.75, 0.38]]
    _invalid(data, "one side")


def test_rejects_duplicate_zone_and_gate_ids() -> None:
    data = base_config()
    data["zones"][1]["zone_id"] = "counter"
    _invalid(data, "duplicate zone_id")
    data = base_config()
    data["gates"][1]["gate_id"] = "door"
    _invalid(data, "duplicate gate_id")
    data = base_config()
    data["zones"][0]["zone_id"] = "door"
    _invalid(data, "both a gate and a zone")


def test_rejects_invalid_thresholds() -> None:
    data = base_config()
    data["thresholds"] = {"zones": {"max_gap_ms": 0}}
    _invalid(data, "max_gap_ms")
    data["thresholds"] = {"zones": {"max_gap_ms": 9000}, "sessions": {"track_retention_ms": 5000}}
    _invalid(data, "track_retention_ms")
    data["thresholds"] = {"crossing": {"max_completion_ms": -1}}
    _invalid(data, "max_completion_ms")
    data["thresholds"] = {"zones": {"enter_ms": 1.5}}
    _invalid(data, "enter_ms")


def test_rejects_unknown_fields_bad_json_and_missing_file(tmp_path: Path) -> None:
    data = base_config()
    data["gates"][0]["direction"] = "in"
    _invalid(data, "Extra inputs")
    with pytest.raises(CameraConfigError, match="not valid JSON"):
        parse_camera_config("{nope", source_name="bad.json")
    with pytest.raises(CameraConfigError, match="not found"):
        load_camera_config(tmp_path / "missing.json")


def test_rejects_bad_camera_id_and_unknown_kind() -> None:
    data = base_config()
    data["camera_id"] = "has space"
    _invalid(data, "camera_id")
    data = base_config()
    data["zones"][0]["kind"] = "kitchen"
    _invalid(data, "kind")
