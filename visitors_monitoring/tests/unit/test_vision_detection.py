"""Device selection and the YOLO person adapter with a fake model (no torch, no weights)."""

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from delever_visitors.core.errors import (
    DetectionError,
    InferenceDeviceError,
    ModelWeightsError,
)
from delever_visitors.vision.detection import yolo
from delever_visitors.vision.detection.device import (
    CudaInfo,
    resolve_half_precision,
    select_device,
)
from delever_visitors.vision.detection.yolo import (
    DetectorConfig,
    YoloPersonDetector,
    convert_detections,
    model_version_for,
    person_class_ids,
    resolve_local_weights,
)

NO_GPU = CudaInfo(available=False, device_count=0)
ONE_GPU = CudaInfo(available=True, device_count=1, names=("NVIDIA GeForce RTX 4060 Laptop GPU",))
COCO_LIKE = {0: "person", 1: "bicycle", 2: "car", 56: "chair", 60: "dining table"}


# --- Device selection ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("requested", "info", "expected"),
    [
        ("auto", ONE_GPU, "cuda:0"),
        ("auto", NO_GPU, "cpu"),
        ("cpu", ONE_GPU, "cpu"),
        ("cuda", ONE_GPU, "cuda:0"),
        ("cuda:0", ONE_GPU, "cuda:0"),
        (" CUDA:0 ", ONE_GPU, "cuda:0"),
    ],
)
def test_device_selection(requested: str, info: CudaInfo, expected: str) -> None:
    assert select_device(requested, lambda: info) == expected


def test_cpu_never_queries_the_gpu() -> None:
    def fail() -> CudaInfo:
        raise AssertionError("CUDA probe must not run for cpu")

    assert select_device("cpu", fail) == "cpu"


@pytest.mark.parametrize(
    ("requested", "info", "message"),
    [
        ("cuda", NO_GPU, "no CUDA device"),
        ("cuda:0", NO_GPU, "no CUDA device"),
        ("cuda:1", ONE_GPU, "does not exist"),
        ("gpu", ONE_GPU, "Unsupported device"),
        ("mps", ONE_GPU, "Unsupported device"),
    ],
)
def test_explicit_gpu_that_is_unavailable_fails(
    requested: str, info: CudaInfo, message: str
) -> None:
    with pytest.raises(InferenceDeviceError, match=message):
        select_device(requested, lambda: info)


def test_half_precision_rules() -> None:
    assert resolve_half_precision(True, "cuda", "cuda:0") is True
    assert resolve_half_precision(False, "cuda", "cuda:0") is False
    assert resolve_half_precision(True, "auto", "cpu") is False
    with pytest.raises(InferenceDeviceError, match="Half precision"):
        resolve_half_precision(True, "cpu", "cpu")


# --- Weights -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "reference",
    [
        "https://example.com/yolo11n.pt",
        "http://example.com/model.pt",
        "hub:ultralytics/yolo11n",
        "ul://ultralytics/yolo",
        "s3://bucket/model.pt",
    ],
)
def test_remote_weights_are_rejected(reference: str) -> None:
    with pytest.raises(ModelWeightsError, match="local file"):
        resolve_local_weights(reference)


def test_bare_model_name_is_not_downloaded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)

    with pytest.raises(ModelWeightsError, match="nothing is downloaded"):
        resolve_local_weights("yolo11n.pt")
    assert not (tmp_path / "yolo11n.pt").exists()


@pytest.mark.parametrize("name", ["model.onnx", "model.engine", "model.yaml", "model"])
def test_unsupported_weight_formats(tmp_path: Path, name: str) -> None:
    path = tmp_path / name
    path.write_bytes(b"x")

    with pytest.raises(ModelWeightsError, match=r"expected a PyTorch \.pt"):
        resolve_local_weights(path)


def test_directory_is_not_weights(tmp_path: Path) -> None:
    folder = tmp_path / "weights.pt"
    folder.mkdir()

    with pytest.raises(ModelWeightsError, match="not a file"):
        resolve_local_weights(folder)


def test_existing_local_weights(tmp_path: Path) -> None:
    path = tmp_path / "person detector.pt"
    path.write_bytes(b"fake checkpoint bytes")

    resolved = resolve_local_weights(path)
    version = model_version_for(resolved)

    assert resolved == path.resolve()
    assert version.startswith("person_detector@")
    assert len(version.split("@")[1]) == 12
    assert " " not in version


def test_missing_weights_fail_before_ultralytics_is_imported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def forbidden() -> Any:
        raise AssertionError("Ultralytics must not be imported when weights are missing")

    monkeypatch.setattr(yolo, "import_ultralytics", forbidden)
    config = DetectorConfig(weights=tmp_path / "absent.pt", device="cpu")

    with pytest.raises(ModelWeightsError, match="not found"):
        YoloPersonDetector.load(config)


def test_unavailable_gpu_fails_before_loading(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    weights = tmp_path / "model.pt"
    weights.write_bytes(b"x")
    monkeypatch.setattr(yolo, "import_ultralytics", lambda: pytest.fail("must not load"))
    config = DetectorConfig(weights=weights, device="cuda")

    with pytest.raises(InferenceDeviceError):
        YoloPersonDetector.load(config, cuda_probe=lambda: NO_GPU)


def test_load_uses_offline_ultralytics_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    weights = tmp_path / "model.pt"
    weights.write_bytes(b"x")
    created: list[tuple[str, str]] = []

    class FakeUltralytics:
        @staticmethod
        def YOLO(path: str, task: str) -> Any:  # noqa: N802 - mirrors the library name
            created.append((path, task))
            return FakeModel()

    monkeypatch.setattr(yolo, "import_ultralytics", lambda: FakeUltralytics)

    config = DetectorConfig(weights=weights, device="auto")

    detector = YoloPersonDetector.load(config, cuda_probe=lambda: NO_GPU)

    assert created == [(str(weights.resolve()), "detect")]
    assert detector.device == "cpu"
    assert detector.person_class_ids == (0,)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"confidence": 1.5},
        {"confidence": float("nan")},
        {"iou": 0.0},
        {"image_size": 100},
        {"image_size": 4096},
        {"max_detections": 0},
        {"person_label": "  "},
    ],
)
def test_invalid_detector_config(kwargs: dict[str, Any]) -> None:
    with pytest.raises(ValueError):  # noqa: PT011 - messages differ per field
        DetectorConfig(weights=Path("model.pt"), **kwargs)


# --- Class mapping ----------------------------------------------------------------------------


def test_person_class_is_looked_up_by_name() -> None:
    assert person_class_ids(COCO_LIKE, "person") == (0,)
    assert person_class_ids({0: "car", 7: " Person "}, "person") == (7,)
    assert person_class_ids(["background", "person"], "person") == (1,)


@pytest.mark.parametrize("names", [{}, {0: "occupied", 1: "unoccupied_clean"}])
def test_models_without_person_class_are_rejected(names: dict[int, str]) -> None:
    with pytest.raises(ModelWeightsError):
        person_class_ids(names, "person")


# --- Conversion -------------------------------------------------------------------------------


@dataclass
class Tensorish:
    """Mimics a torch tensor / NumPy array: only `tolist()` is used."""

    values: list[Any]

    def tolist(self) -> list[Any]:
        return self.values


def convert(boxes: list[Any], scores: list[Any], classes: list[Any]) -> tuple[list[Any], int]:
    return convert_detections(
        Tensorish(boxes),
        Tensorish(scores),
        Tensorish(classes),
        class_names=COCO_LIKE,
        allowed_ids=frozenset({0}),
        camera_id="door",
        frame_id=360,
        ts_ms=14_400,
        model_version="yolo@abc123def456",
    )


def test_conversion_preserves_frame_identity() -> None:
    observations, rejected = convert([[0.1, 0.2, 0.3, 0.9]], [0.87], [0.0])

    assert rejected == 0
    (observation,) = observations
    assert observation.camera_id == "door"
    assert observation.frame_id == 360
    assert observation.ts_ms == 14_400
    assert observation.class_name == "person"
    assert observation.confidence == pytest.approx(0.87)
    assert observation.model_version == "yolo@abc123def456"
    assert observation.bbox.x_min == pytest.approx(0.1)
    assert observation.bbox.y_max == pytest.approx(0.9)
    assert observation.track_id is None


def test_other_classes_are_filtered_not_rejected() -> None:
    observations, rejected = convert(
        [[0.1, 0.1, 0.2, 0.2], [0.3, 0.3, 0.4, 0.4]], [0.9, 0.8], [2, 56]
    )

    assert observations == []
    assert rejected == 0


def test_empty_detections() -> None:
    assert convert([], [], []) == ([], 0)


def test_tiny_overshoot_is_clamped() -> None:
    observations, rejected = convert([[-0.0004, 0.0, 1.0006, 1.0]], [0.5], [0])

    assert rejected == 0
    assert observations[0].bbox.x_min == 0.0
    assert observations[0].bbox.x_max == 1.0


@pytest.mark.parametrize(
    ("box", "score"),
    [
        ([0.1, 0.2, math.nan, 0.9], 0.5),
        ([0.1, 0.2, math.inf, 0.9], 0.5),
        ([0.1, 0.2, 1.2, 0.9], 0.5),
        ([-0.1, 0.2, 0.3, 0.9], 0.5),
        ([0.3, 0.2, 0.3, 0.9], 0.5),  # zero width
        ([0.4, 0.2, 0.3, 0.9], 0.5),  # inverted
        ([0.1, 0.2, 0.3], 0.5),  # three values
        ([0.1, 0.2, 0.3, 0.9], 1.5),
        ([0.1, 0.2, 0.3, 0.9], math.nan),
        ([0.1, 0.2, 0.3, 0.9], -0.1),
        (["a", 0.2, 0.3, 0.9], 0.5),
    ],
)
def test_invalid_values_are_rejected(box: list[Any], score: float) -> None:
    observations, rejected = convert([box, [0.1, 0.1, 0.2, 0.2]], [score, 0.9], [0, 0])

    assert rejected == 1
    assert len(observations) == 1  # the valid row survives


def test_mismatched_lengths_are_an_error() -> None:
    with pytest.raises(DetectionError, match="different lengths"):
        convert([[0.1, 0.1, 0.2, 0.2]], [0.9, 0.8], [0])


# --- Detector with a fake model ---------------------------------------------------------------


@dataclass
class FakeBoxes:
    xyxyn: Tensorish
    conf: Tensorish
    cls: Tensorish


@dataclass
class FakeResult:
    boxes: FakeBoxes | None


@dataclass
class FakeModel:
    names: dict[int, str] = field(default_factory=lambda: dict(COCO_LIKE))
    results: Sequence[Any] = ()
    calls: list[dict[str, Any]] = field(default_factory=list)
    error: Exception | None = None

    def predict(self, source: Any, **kwargs: Any) -> Sequence[Any]:
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return self.results


def detector_for(model: FakeModel, **config: Any) -> YoloPersonDetector:
    return YoloPersonDetector(
        model,
        config=DetectorConfig(weights=Path("model.pt"), **config),
        device="cpu",
        half=False,
        model_version="yolo@abc123def456",
    )


def test_detector_passes_inference_settings() -> None:
    model = FakeModel(results=[FakeResult(None)])
    detector = detector_for(model, confidence=0.4, iou=0.5, image_size=960)

    assert detector.detect(object(), camera_id="door", frame_id=0, ts_ms=0) == []

    (call,) = model.calls
    assert call["conf"] == 0.4
    assert call["iou"] == 0.5
    assert call["imgsz"] == 960
    assert call["device"] == "cpu"
    assert call["half"] is False
    assert call["classes"] == [0]
    assert call["verbose"] is False


def test_detector_returns_person_observations_and_counts_rejects() -> None:
    boxes = FakeBoxes(
        xyxyn=Tensorish([[0.1, 0.2, 0.3, 0.9], [0.5, 0.5, math.nan, 0.6]]),
        conf=Tensorish([0.9, 0.8]),
        cls=Tensorish([0.0, 0.0]),
    )
    detector = detector_for(FakeModel(results=[FakeResult(boxes)]))

    observations = detector.detect(object(), camera_id="door", frame_id=12, ts_ms=480)

    assert len(observations) == 1
    assert observations[0].frame_id == 12
    assert detector.rejected_detections == 1


def test_inference_failure_is_a_detection_error() -> None:
    detector = detector_for(FakeModel(error=RuntimeError("CUDA out of memory")))

    with pytest.raises(DetectionError, match="frame 7"):
        detector.detect(object(), camera_id="door", frame_id=7, ts_ms=280)


def test_detector_requires_a_person_class() -> None:
    with pytest.raises(ModelWeightsError):
        detector_for(FakeModel(names={0: "occupied", 1: "unoccupied_dirty"}))
