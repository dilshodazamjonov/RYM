"""Ultralytics YOLO person detector (inference only, offline).

Safety rules applied before Ultralytics is touched
--------------------------------------------------
* The weights must be an existing local `.pt` file. URLs, hub references and
  bare model names (which Ultralytics would download) are rejected.
* Ultralytics is imported in offline mode (see `optional_deps`), so it does
  not download assets or install packages.
* The model is loaded once, in `YoloPersonDetector.load`, never at import.

Detections
----------
The person class is looked up by name in the model's own class mapping
(`model.names`), not assumed to be index 0. Boxes come from Ultralytics'
`xyxyn` (normalised to the original frame, which is never resized here).
Values within 1e-3 outside [0, 1] are clamped; non-finite values,
out-of-range confidences, larger overshoots and empty boxes are rejected and
counted in `rejected_detections`. There is no tracking and no identity: each
detection is an independent observation of one frame.
"""

import hashlib
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Protocol, Self

from delever_visitors.core.errors import DetectionError, ModelWeightsError
from delever_visitors.core.logging_config import get_logger
from delever_visitors.domain.observations import BoundingBox, DetectionObservation
from delever_visitors.vision.detection.device import (
    CudaInfo,
    probe_cuda,
    resolve_half_precision,
    select_device,
)
from delever_visitors.vision.optional_deps import import_ultralytics

SUPPORTED_WEIGHT_SUFFIXES: Final = frozenset({".pt"})
COORDINATE_TOLERANCE: Final = 1e-3
_REMOTE_PREFIXES: Final = ("http:", "https:", "ftp:", "hub:", "ul:", "s3:", "gs:")
_HASH_CHUNK_BYTES: Final = 1 << 20

_logger = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class DetectorConfig:
    weights: Path
    device: str = "auto"
    confidence: float = 0.30
    iou: float = 0.45
    image_size: int = 640
    half: bool = False
    person_label: str = "person"
    max_detections: int = 300

    def __post_init__(self) -> None:
        if not (math.isfinite(self.confidence) and 0.0 <= self.confidence <= 1.0):
            raise ValueError("confidence must be within [0, 1]")
        if not (math.isfinite(self.iou) and 0.0 < self.iou <= 1.0):
            raise ValueError("iou must be within (0, 1]")
        if not 32 <= self.image_size <= 2048 or self.image_size % 32:
            raise ValueError("image_size must be a multiple of 32 between 32 and 2048")
        if self.max_detections < 1:
            raise ValueError("max_detections must be at least 1")
        if not self.person_label.strip():
            raise ValueError("person_label must not be empty")


class PredictModel(Protocol):
    """The part of `ultralytics.YOLO` the adapter uses (fakes implement it in tests)."""

    @property
    def names(self) -> Mapping[int, str] | Sequence[str]: ...

    def predict(self, source: Any, **kwargs: Any) -> Sequence[Any]: ...


# --- Weights ----------------------------------------------------------------------------


def resolve_local_weights(path: str | Path) -> Path:
    """Return the absolute path of an existing local `.pt` file, or raise."""
    text = str(path).strip()
    lowered = text.lower()
    if "://" in text or lowered.startswith(_REMOTE_PREFIXES):
        raise ModelWeightsError(
            "Model weights must be a local file; URLs and remote references are not allowed"
        )
    candidate = Path(text).expanduser()
    if candidate.suffix.lower() not in SUPPORTED_WEIGHT_SUFFIXES:
        raise ModelWeightsError(
            f"Unsupported weights file {candidate.name!r}; expected a PyTorch .pt checkpoint"
        )
    if not candidate.exists():
        raise ModelWeightsError(
            f"Model weights not found: {candidate}. Place the file there yourself; "
            "nothing is downloaded automatically."
        )
    if not candidate.is_file():
        raise ModelWeightsError(f"Model weights path is not a file: {candidate}")
    return candidate.resolve()


def weights_fingerprint(path: Path) -> str:
    """First 12 hex characters of the file's SHA-256 (identifies the exact checkpoint)."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(_HASH_CHUNK_BYTES), b""):
            digest.update(chunk)
    return digest.hexdigest()[:12]


def model_version_for(path: Path) -> str:
    stem = "_".join(path.stem.split()) or "model"
    return f"{stem}@{weights_fingerprint(path)}"


def person_class_ids(names: Mapping[int, str] | Sequence[str], label: str) -> tuple[int, ...]:
    """Indices whose class name equals `label` (case and surrounding space ignored)."""
    mapping = dict(enumerate(names)) if isinstance(names, Sequence) else dict(names)
    if not mapping:
        raise ModelWeightsError("The model has no class names")
    wanted = label.strip().lower()
    ids = tuple(
        sorted(int(i) for i, name in mapping.items() if str(name).strip().lower() == wanted)
    )
    if not ids:
        sample = ", ".join(str(name) for _, name in sorted(mapping.items())[:10])
        raise ModelWeightsError(
            f"The model has no {label!r} class (classes include: {sample}); "
            "use a detector trained with a person class"
        )
    return ids


# --- Conversion -------------------------------------------------------------------------


def _as_list(values: Any) -> list[Any]:
    """Tensor / array / sequence to a plain Python list (CUDA tensors are copied)."""
    if values is None:
        return []
    if hasattr(values, "tolist"):
        result = values.tolist()
        return list(result) if isinstance(result, list) else [result]
    return list(values)


def _clamp_unit(value: float) -> float | None:
    if not math.isfinite(value):
        return None
    if -COORDINATE_TOLERANCE <= value < 0.0:
        return 0.0
    if 1.0 < value <= 1.0 + COORDINATE_TOLERANCE:
        return 1.0
    return value if 0.0 <= value <= 1.0 else None


def convert_detections(
    boxes_xyxyn: Any,
    confidences: Any,
    class_ids: Any,
    *,
    class_names: Mapping[int, str],
    allowed_ids: frozenset[int],
    camera_id: str,
    frame_id: int,
    ts_ms: int,
    model_version: str,
) -> tuple[list[DetectionObservation], int]:
    """Validated observations for allowed classes, plus the number of rejected rows."""
    boxes, scores, classes = _as_list(boxes_xyxyn), _as_list(confidences), _as_list(class_ids)
    if not len(boxes) == len(scores) == len(classes):
        raise DetectionError("Detector returned boxes, scores and classes of different lengths")
    observations: list[DetectionObservation] = []
    rejected = 0
    for box, score, cls in zip(boxes, scores, classes, strict=True):
        try:
            class_id = int(cls)
            confidence = float(score)
            coords = [float(value) for value in box]
        except (TypeError, ValueError):
            rejected += 1
            continue
        if class_id not in allowed_ids:
            continue
        clamped = [_clamp_unit(value) for value in coords]
        if (
            len(coords) != 4
            or not math.isfinite(confidence)
            or not 0.0 <= confidence <= 1.0
            or any(value is None for value in clamped)
        ):
            rejected += 1
            continue
        x_min, y_min, x_max, y_max = (float(value) for value in clamped if value is not None)
        if x_max <= x_min or y_max <= y_min:
            rejected += 1
            continue
        observations.append(
            DetectionObservation(
                camera_id=camera_id,
                frame_id=frame_id,
                ts_ms=ts_ms,
                bbox=BoundingBox(x_min=x_min, y_min=y_min, x_max=x_max, y_max=y_max),
                class_name=class_names[class_id].strip(),
                confidence=confidence,
                model_version=model_version,
            )
        )
    return observations, rejected


# --- Detector ---------------------------------------------------------------------------


class YoloPersonDetector:
    """`domain.observations.Detector` implementation for person boxes."""

    def __init__(
        self,
        model: PredictModel,
        *,
        config: DetectorConfig,
        device: str,
        half: bool,
        model_version: str,
    ) -> None:
        names = model.names
        mapping = dict(enumerate(names)) if isinstance(names, Sequence) else dict(names)
        self._class_names = {int(i): str(name) for i, name in mapping.items()}
        self._class_ids = person_class_ids(names, config.person_label)
        self._model = model
        self._config = config
        self._device = device
        self._half = half
        self._model_version = model_version
        self.rejected_detections = 0

    @classmethod
    def load(
        cls, config: DetectorConfig, *, cuda_probe: Callable[[], CudaInfo] = probe_cuda
    ) -> Self:
        """Validate weights and device, then load the model once (offline)."""
        weights = resolve_local_weights(config.weights)
        device = select_device(config.device, cuda_probe)
        half = resolve_half_precision(config.half, config.device, device)
        if config.half and not half:
            _logger.warning("Half precision disabled: device 'auto' resolved to cpu")
        model_version = model_version_for(weights)
        ultralytics = import_ultralytics()
        try:
            model = ultralytics.YOLO(str(weights), task="detect")
        except Exception as exc:
            raise ModelWeightsError(
                f"Could not load {weights.name} with Ultralytics ({type(exc).__name__}: {exc})"
            ) from exc
        task = getattr(model, "task", "detect")
        if task != "detect":
            raise ModelWeightsError(
                f"{weights.name} is a {task!r} model; a detection model is needed"
            )
        _logger.info("Loaded %s on %s (half=%s)", model_version, device, half)
        return cls(model, config=config, device=device, half=half, model_version=model_version)

    @property
    def model_version(self) -> str:
        return self._model_version

    @property
    def device(self) -> str:
        return self._device

    @property
    def half(self) -> bool:
        return self._half

    @property
    def person_class_ids(self) -> tuple[int, ...]:
        return self._class_ids

    def detect(
        self, frame: Any, *, camera_id: str, frame_id: int, ts_ms: int
    ) -> list[DetectionObservation]:
        try:
            results = self._model.predict(
                source=frame,
                conf=self._config.confidence,
                iou=self._config.iou,
                imgsz=self._config.image_size,
                device=self._device,
                half=self._half,
                classes=list(self._class_ids),
                max_det=self._config.max_detections,
                verbose=False,
            )
        except Exception as exc:  # backend errors vary (CUDA out of memory, ...)
            raise DetectionError(
                f"Inference failed on frame {frame_id} ({type(exc).__name__}: {exc})"
            ) from exc
        if not results:
            return []
        boxes = getattr(results[0], "boxes", None)
        if boxes is None:
            return []
        observations, rejected = convert_detections(
            boxes.xyxyn,
            boxes.conf,
            boxes.cls,
            class_names=self._class_names,
            allowed_ids=frozenset(self._class_ids),
            camera_id=camera_id,
            frame_id=frame_id,
            ts_ms=ts_ms,
            model_version=self._model_version,
        )
        if rejected:
            self.rejected_detections += rejected
            _logger.warning("Frame %d: rejected %d invalid detection(s)", frame_id, rejected)
        return observations
