"""Framework-independent per-frame detection contract.

Observations are high-frequency, per-frame records. They are kept separate
from business events (`domain.events`) and are never embedded in them.

Coordinate convention
---------------------
Boxes use normalised image coordinates, matching the camera configuration's
polygon convention (unoccupied_tables/configs/camera_config.schema.json):

* origin (0, 0) at the top-left corner of the full frame;
* x grows to the right, y grows downwards;
* values are fractions of frame width / height in [0, 1];
* order is (x_min, y_min, x_max, y_max), i.e. Ultralytics `xyxyn`.

Detector adapters must clamp tiny numeric overshoots into [0, 1] before
building a `BoundingBox`; the contract rejects out-of-range values.
"""

from collections.abc import Sequence
from typing import Protocol, Self

from pydantic import BaseModel, ConfigDict, model_validator

from delever_visitors.domain.primitives import (
    Confidence,
    FrameIndex,
    Identifier,
    Label,
    NormalizedCoordinate,
    TimestampMs,
)


class BoundingBox(BaseModel):
    """Axis-aligned box in normalised frame coordinates (see module docstring)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    x_min: NormalizedCoordinate
    y_min: NormalizedCoordinate
    x_max: NormalizedCoordinate
    y_max: NormalizedCoordinate

    @model_validator(mode="after")
    def check_ordering(self) -> Self:
        if self.x_max <= self.x_min:
            raise ValueError("x_max must be greater than x_min (positive width)")
        if self.y_max <= self.y_min:
            raise ValueError("y_max must be greater than y_min (positive height)")
        return self

    @property
    def width(self) -> float:
        return self.x_max - self.x_min

    @property
    def height(self) -> float:
        return self.y_max - self.y_min

    @property
    def bottom_center(self) -> tuple[float, float]:
        """Ground-contact anchor used for zone membership and heatmaps."""
        return ((self.x_min + self.x_max) / 2.0, self.y_max)


class DetectionObservation(BaseModel):
    """One detection in one frame, optionally associated with a track/zone/table."""

    model_config = ConfigDict(frozen=True, extra="forbid", protected_namespaces=())

    camera_id: Identifier
    frame_id: FrameIndex
    ts_ms: TimestampMs
    bbox: BoundingBox
    # Raw detector class name (e.g. "person", "unoccupied_dirty"). Table classes
    # are normalised with `domain.tables.normalize_table_label`.
    class_name: Label
    confidence: Confidence
    track_id: Identifier | None = None
    zone_id: Identifier | None = None
    table_id: Identifier | None = None
    # Identifies weights + inference settings, e.g. "yolo11n-coco@<checkpoint-hash>".
    model_version: Identifier


class Detector[FrameT](Protocol):
    """Minimal interface for future detector implementations.

    `FrameT` is implementation-specific (for example a NumPy BGR array); the
    domain never inspects it. Implementations live outside `domain`, must not
    load weights at import time and run outside the API event loop.
    """

    @property
    def model_version(self) -> str: ...

    def detect(
        self, frame: FrameT, *, camera_id: str, frame_id: int, ts_ms: int
    ) -> Sequence[DetectionObservation]: ...
