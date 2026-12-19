"""Dedicated doorway detection: detect in a crop of the original frame, report full-frame boxes.

The crop is derived from a counting gate of the camera configuration (read-only):
the bounding box of its threshold and interior endpoints, widened sideways by
`pad_x`, extended upwards by `head_room` (people stand on the gate line; their
heads are higher in the image) and downwards by `pad_bottom`, all in normalised
frame units, then clipped to the frame and rounded outwards to whole pixels.

`CropDetector` wraps any detector with the `Detector` interface. It cuts the
crop out of the original-resolution BGR frame (a view, no resize), runs the
wrapped detector on it, and maps every box back:

    x_full = (crop_x0_px + x_crop * crop_width_px) / frame_width_px

(same for y). Frame index and timestamp are those of the original frame, so the
records written by `worker.run_detection` keep the original timeline and the
full frame size, and every downstream tool reads them unchanged.

Boxes touching an inner crop edge (a crop edge that is not also a frame edge)
are cut by the crop, not by the camera: they are partial people whose foot
point is wrong. They are dropped by default (`drop_crop_clipped`) and counted.
"""

import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from delever_visitors.domain.frame_observations import FrameObservationRecord
from delever_visitors.domain.observations import BoundingBox, DetectionObservation

# A box edge within this many pixels of an inner crop edge counts as cut by the crop.
CROP_EDGE_TOLERANCE_PX: Final = 2.0


@dataclass(frozen=True, slots=True)
class CropRegion:
    """A crop in normalised frame coordinates (0 <= x0 < x1 <= 1, same for y)."""

    x0: float
    y0: float
    x1: float
    y1: float

    def __post_init__(self) -> None:
        values = (self.x0, self.y0, self.x1, self.y1)
        if not all(math.isfinite(v) and 0.0 <= v <= 1.0 for v in values):
            raise ValueError(f"crop coordinates must be within [0, 1]: {values}")
        if not (self.x0 < self.x1 and self.y0 < self.y1):
            raise ValueError(f"crop must have a positive size: {values}")

    def pixels(self, width: int, height: int) -> tuple[int, int, int, int]:
        """Pixel bounds (x0, y0, x1, y1), rounded outwards, x1/y1 exclusive."""
        return (
            max(0, math.floor(self.x0 * width)),
            max(0, math.floor(self.y0 * height)),
            min(width, math.ceil(self.x1 * width)),
            min(height, math.ceil(self.y1 * height)),
        )


def crop_from_gate(
    points: list[tuple[float, float]],
    *,
    pad_x: float,
    head_room: float,
    pad_bottom: float,
) -> CropRegion:
    """Crop around gate points (threshold and interior endpoints), clipped to the frame."""
    if not points:
        raise ValueError("a gate needs at least one point")
    if min(pad_x, head_room, pad_bottom) < 0:
        raise ValueError("padding must not be negative")
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return CropRegion(
        x0=max(0.0, min(xs) - pad_x),
        y0=max(0.0, min(ys) - head_room),
        x1=min(1.0, max(xs) + pad_x),
        y1=min(1.0, max(ys) + pad_bottom),
    )


def gate_points(config_path: Path, gate_id: str) -> list[tuple[float, float]]:
    """Threshold and interior endpoints of one gate of a visitor-events camera configuration."""
    data = json.loads(config_path.read_text(encoding="utf-8"))
    for gate in data.get("gates", []):
        if gate.get("gate_id") == gate_id:
            points = [*gate["threshold"], *gate["interior"]]
            return [(float(x), float(y)) for x, y in points]
    raise ValueError(f"{config_path.name} has no gate {gate_id!r}")


def map_to_frame(
    box: BoundingBox, crop_px: tuple[int, int, int, int], width: int, height: int
) -> BoundingBox:
    """Crop-normalised box -> full-frame normalised box."""
    cx0, cy0, cx1, cy1 = crop_px
    cw, ch = cx1 - cx0, cy1 - cy0

    def fx(value: float) -> float:
        return min(1.0, max(0.0, (cx0 + value * cw) / width))

    def fy(value: float) -> float:
        return min(1.0, max(0.0, (cy0 + value * ch) / height))

    return BoundingBox(
        x_min=fx(box.x_min), y_min=fy(box.y_min), x_max=fx(box.x_max), y_max=fy(box.y_max)
    )


def cut_by_crop(
    box: BoundingBox, crop_px: tuple[int, int, int, int], width: int, height: int
) -> bool:
    """True if the (crop-normalised) box touches a crop edge that is not a frame edge."""
    cx0, cy0, cx1, cy1 = crop_px
    cw, ch = cx1 - cx0, cy1 - cy0
    tol = CROP_EDGE_TOLERANCE_PX
    return (
        (cx0 > 0 and box.x_min * cw <= tol)
        or (cy0 > 0 and box.y_min * ch <= tol)
        or (cx1 < width and box.x_max * cw >= cw - tol)
        or (cy1 < height and box.y_max * ch >= ch - tol)
    )


class CropDetector:
    """Runs a detector on a crop of each frame and returns full-frame boxes."""

    def __init__(self, inner: Any, region: CropRegion, *, drop_crop_clipped: bool = True) -> None:
        self._inner = inner
        self.region = region
        self._drop = drop_crop_clipped
        self.dropped_crop_clipped = 0
        self.kept = 0

    @property
    def model_version(self) -> str:
        return str(self._inner.model_version)

    def detect(
        self, frame: Any, *, camera_id: str, frame_id: int, ts_ms: int
    ) -> list[DetectionObservation]:
        height, width = frame.shape[:2]
        crop_px = self.region.pixels(width, height)
        x0, y0, x1, y1 = crop_px
        found = self._inner.detect(
            frame[y0:y1, x0:x1], camera_id=camera_id, frame_id=frame_id, ts_ms=ts_ms
        )
        mapped: list[DetectionObservation] = []
        for observation in found:
            if self._drop and cut_by_crop(observation.bbox, crop_px, width, height):
                self.dropped_crop_clipped += 1
                continue
            bbox = map_to_frame(observation.bbox, crop_px, width, height)
            mapped.append(observation.model_copy(update={"bbox": bbox}))
        self.kept += len(mapped)
        return mapped


def inner_region(region: CropRegion, margin: float) -> CropRegion:
    """The crop shrunk by `margin` on every edge that is not a frame edge."""
    return CropRegion(
        x0=region.x0 + margin if region.x0 > 0 else 0.0,
        y0=region.y0 + margin if region.y0 > 0 else 0.0,
        x1=region.x1 - margin if region.x1 < 1 else 1.0,
        y1=region.y1 - margin if region.y1 < 1 else 1.0,
    )


def _centre_inside(box: BoundingBox, region: CropRegion) -> bool:
    cx = (box.x_min + box.x_max) / 2
    cy = (box.y_min + box.y_max) / 2
    return region.x0 <= cx < region.x1 and region.y0 <= cy < region.y1


def fuse_records(
    global_record: FrameObservationRecord,
    door_record: FrameObservationRecord,
    inner: CropRegion,
    *,
    run_id: str,
) -> FrameObservationRecord:
    """One frame: global boxes centred outside `inner`, doorway boxes centred inside it.

    Each detection comes from exactly one pipeline, so nothing is counted twice.
    Both records must describe the same frame (camera, index, time and size).
    """
    same = (
        global_record.camera_id == door_record.camera_id
        and global_record.frame_index == door_record.frame_index
        and global_record.ts_ms == door_record.ts_ms
        and (global_record.frame_width, global_record.frame_height)
        == (door_record.frame_width, door_record.frame_height)
    )
    if not same:
        raise ValueError(
            f"cannot fuse frame {global_record.frame_index} ({global_record.ts_ms} ms) with "
            f"frame {door_record.frame_index} ({door_record.ts_ms} ms)"
        )
    detections = tuple(
        [d for d in global_record.detections if not _centre_inside(d.bbox, inner)]
        + [d for d in door_record.detections if _centre_inside(d.bbox, inner)]
    )
    return global_record.model_copy(update={"run_id": run_id, "detections": detections})
