import math
from collections.abc import Sequence
from typing import Any

import pytest
from pydantic import ValidationError

from delever_visitors.core.errors import UnrecognizedModelLabelError
from delever_visitors.domain.observations import BoundingBox, DetectionObservation, Detector
from delever_visitors.domain.tables import TABLE_MODEL_LABELS, TableState, normalize_table_label


def box(**overrides: Any) -> dict[str, Any]:
    values: dict[str, Any] = {"x_min": 0.10, "y_min": 0.20, "x_max": 0.30, "y_max": 0.60}
    values.update(overrides)
    return values


def observation_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "camera_id": "door",
        "frame_id": 360,
        "ts_ms": 12_000,
        "bbox": box(),
        "class_name": "person",
        "confidence": 0.82,
        "model_version": "yolo11n-coco",
    }
    payload.update(overrides)
    return payload


# --- Bounding boxes -------------------------------------------------------------


def test_valid_bounding_box_geometry() -> None:
    bbox = BoundingBox.model_validate(box())

    assert bbox.width == pytest.approx(0.20)
    assert bbox.height == pytest.approx(0.40)
    assert bbox.bottom_center == pytest.approx((0.20, 0.60))


def test_full_frame_box_is_valid() -> None:
    bbox = BoundingBox(x_min=0.0, y_min=0.0, x_max=1.0, y_max=1.0)

    assert bbox.width == 1.0
    assert bbox.height == 1.0


@pytest.mark.parametrize(
    "overrides",
    [
        {"x_max": 0.10},  # zero width
        {"y_max": 0.20},  # zero height
        {"x_min": 0.40},  # x_min > x_max
        {"y_min": 0.70},  # y_min > y_max
    ],
)
def test_bounding_box_ordering_and_positive_size(overrides: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        BoundingBox.model_validate(box(**overrides))


@pytest.mark.parametrize("field", ["x_min", "y_min", "x_max", "y_max"])
@pytest.mark.parametrize("value", [-0.01, 1.01, math.nan, math.inf, -math.inf, True, None])
def test_bounding_box_coordinate_validation(field: str, value: object) -> None:
    with pytest.raises(ValidationError):
        BoundingBox.model_validate(box(**{field: value}))


def test_bounding_box_requires_all_coordinates() -> None:
    values = box()
    del values["y_max"]

    with pytest.raises(ValidationError):
        BoundingBox.model_validate(values)


# --- Detection observations -----------------------------------------------------


def test_valid_observation_with_optional_associations() -> None:
    observation = DetectionObservation.model_validate(
        observation_payload(track_id="P03", zone_id="cashier", table_id="T04")
    )

    assert observation.track_id == "P03"
    assert observation.zone_id == "cashier"
    assert observation.table_id == "T04"
    assert observation.bbox.x_max == pytest.approx(0.30)


def test_observation_serialises_only_structured_values() -> None:
    observation = DetectionObservation.model_validate(observation_payload())

    dumped = observation.model_dump(mode="json")

    assert set(dumped) == {
        "camera_id",
        "frame_id",
        "ts_ms",
        "bbox",
        "class_name",
        "confidence",
        "track_id",
        "zone_id",
        "table_id",
        "model_version",
    }
    assert DetectionObservation.model_validate_json(observation.model_dump_json()) == observation


@pytest.mark.parametrize(
    "overrides",
    [
        {"frame_id": -1},
        {"frame_id": 1.0},
        {"ts_ms": -5},
        {"confidence": 1.2},
        {"confidence": -0.1},
        {"class_name": ""},
        {"class_name": " person"},
        {"camera_id": ""},
        {"track_id": ""},
        {"model_version": ""},
        {"bbox": box(x_max=0.05)},
        {"frame": [[0, 0, 0]]},
    ],
)
def test_invalid_observations(overrides: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        DetectionObservation.model_validate(observation_payload(**overrides))


def test_observation_requires_model_version() -> None:
    payload = observation_payload()
    del payload["model_version"]

    with pytest.raises(ValidationError, match="model_version"):
        DetectionObservation.model_validate(payload)


def test_class_names_may_contain_inner_spaces() -> None:
    observation = DetectionObservation.model_validate(observation_payload(class_name="wine glass"))

    assert observation.class_name == "wine glass"


def test_detector_protocol_is_framework_independent() -> None:
    class FakeDetector:
        @property
        def model_version(self) -> str:
            return "fake-1"

        def detect(
            self, frame: list[int], *, camera_id: str, frame_id: int, ts_ms: int
        ) -> Sequence[DetectionObservation]:
            return [
                DetectionObservation(
                    camera_id=camera_id,
                    frame_id=frame_id,
                    ts_ms=ts_ms,
                    bbox=BoundingBox(x_min=0.1, y_min=0.1, x_max=0.2, y_max=0.3),
                    class_name="person",
                    confidence=0.9,
                    model_version=self.model_version,
                )
            ]

    detector: Detector[list[int]] = FakeDetector()

    results = detector.detect([0], camera_id="door", frame_id=0, ts_ms=0)

    assert len(results) == 1
    assert results[0].model_version == "fake-1"


# --- Table model label normalisation ---------------------------------------------


@pytest.mark.parametrize(
    ("label", "state"),
    [
        ("occupied", TableState.OCCUPIED),
        ("unoccupied_clean", TableState.CLEAR),
        ("unoccupied_dirty", TableState.DIRTY),
        (" Unoccupied_Dirty ", TableState.DIRTY),
    ],
)
def test_table_label_normalisation(label: str, state: TableState) -> None:
    assert normalize_table_label(label) is state


@pytest.mark.parametrize(
    "label", ["", "unknown", "clear", "clean", "dirty", "empty", "table", "unoccupied"]
)
def test_unrecognised_table_labels_are_never_treated_as_clear(label: str) -> None:
    with pytest.raises(UnrecognizedModelLabelError):
        normalize_table_label(label)


def test_unknown_is_not_a_model_label() -> None:
    assert TableState.UNKNOWN not in TABLE_MODEL_LABELS.values()
    assert set(TABLE_MODEL_LABELS) == {"occupied", "unoccupied_clean", "unoccupied_dirty"}


def test_unrecognised_label_error_is_a_value_error() -> None:
    with pytest.raises(ValueError, match="unoccupied_clean"):
        normalize_table_label("mystery")
