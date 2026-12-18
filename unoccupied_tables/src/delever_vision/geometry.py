"""2D polygon and bounding-box geometry helpers for tabletop and seat matching."""

from __future__ import annotations

from typing import Sequence

import cv2
import numpy as np

from delever_vision.config import Point2D


def denormalize_polygon(
    polygon: Sequence[Point2D], width: int, height: int
) -> np.ndarray:
    """Convert normalized [0..1] polygon vertices to integer pixel coordinates."""
    pts = np.array(
        [[int(round(x * width)), int(round(y * height))] for x, y in polygon],
        dtype=np.int32,
    )
    return pts


def polygon_to_bbox(polygon: Sequence[Point2D]) -> tuple[float, float, float, float]:
    """Return axis-aligned bounding box (x1, y1, x2, y2) of a normalized polygon."""
    xs = [p[0] for p in polygon]
    ys = [p[1] for p in polygon]
    return (min(xs), min(ys), max(xs), max(ys))


def point_in_polygon(x: float, y: float, polygon: Sequence[Point2D]) -> bool:
    """Ray-casting point-in-polygon check in normalized coordinates."""
    inside = False
    n = len(polygon)
    j = n - 1
    for i in range(n):
        xi, yi = polygon[i]
        xj, yj = polygon[j]
        intersects = ((yi > y) != (yj > y)) and (
            x < (xj - xi) * (y - yi) / ((yj - yi) + 1e-12) + xi
        )
        if intersects:
            inside = not inside
        j = i
    return inside


def bbox_intersection_area(
    a: tuple[float, float, float, float], b: tuple[float, float, float, float]
) -> float:
    x1 = max(a[0], b[0])
    y1 = max(a[1], b[1])
    x2 = min(a[2], b[2])
    y2 = min(a[3], b[3])
    return max(0.0, x2 - x1) * max(0.0, y2 - y1)


def bbox_area(box: tuple[float, float, float, float]) -> float:
    return max(0.0, box[2] - box[0]) * max(0.0, box[3] - box[1])


def bbox_iou(
    a: tuple[float, float, float, float], b: tuple[float, float, float, float]
) -> float:
    inter = bbox_intersection_area(a, b)
    if inter <= 0.0:
        return 0.0
    union = bbox_area(a) + bbox_area(b) - inter
    return inter / max(union, 1e-12)


def polygon_mask(
    polygon: Sequence[Point2D], width: int, height: int
) -> np.ndarray:
    """Rasterize a normalized polygon onto a binary mask (uint8, values 0 or 1)."""
    mask = np.zeros((height, width), dtype=np.uint8)
    pts = denormalize_polygon(polygon, width, height)
    cv2.fillPoly(mask, [pts], 1)
    return mask


def box_overlap_with_polygon_ratio(
    box_norm: tuple[float, float, float, float],
    polygon: Sequence[Point2D],
    grid_size: int = 128,
) -> tuple[float, float]:
    """Compute overlap between a normalized bbox and a normalized polygon.

    Returns:
        (fraction_of_box_inside_polygon, fraction_of_polygon_covered_by_box)
    """
    poly_mask = polygon_mask(polygon, grid_size, grid_size)
    poly_area = float(poly_mask.sum())
    if poly_area <= 0.0:
        return 0.0, 0.0

    x1 = max(0, min(grid_size, int(round(box_norm[0] * grid_size))))
    y1 = max(0, min(grid_size, int(round(box_norm[1] * grid_size))))
    x2 = max(0, min(grid_size, int(round(box_norm[2] * grid_size))))
    y2 = max(0, min(grid_size, int(round(box_norm[3] * grid_size))))

    box_w = max(0, x2 - x1)
    box_h = max(0, y2 - y1)
    box_pixels = float(box_w * box_h)
    if box_pixels <= 0.0:
        return 0.0, 0.0

    inter = float(poly_mask[y1:y2, x1:x2].sum())
    return inter / box_pixels, inter / poly_area


def crop_tabletop(
    frame: np.ndarray,
    table_outline: Sequence[Point2D],
    padding: float = 0.04,
) -> np.ndarray:
    """Crop the tabletop region (with small context padding) for incident evidence."""
    h, w = frame.shape[:2]
    x1, y1, x2, y2 = polygon_to_bbox(table_outline)
    px1 = max(0, int(round((x1 - padding) * w)))
    py1 = max(0, int(round((y1 - padding) * h)))
    px2 = min(w, int(round((x2 + padding) * w)))
    py2 = min(h, int(round((y2 + padding) * h)))
    return frame[py1:py2, px1:px2].copy()
