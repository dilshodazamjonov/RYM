"""Lighting-invariant tabletop change scorer for fixed-camera dining rooms.

Compares a live tabletop crop against a saved clean-table reference using:
1. CLAHE-normalized luminance Zero-Mean Normalized Cross-Correlation (ZNCC),
   which is invariant to linear brightness/contrast shifts (e.g. window clouds).
2. Sobel gradient-magnitude edge-density gain, which detects newly added dishes,
   glasses, trays, and cups while ignoring smooth lighting gradients.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

import cv2
import numpy as np

from delever_vision.config import Point2D
from delever_vision.geometry import crop_tabletop, denormalize_polygon, polygon_to_bbox


@dataclass(frozen=True)
class TabletopChangeResult:
    zncc_dissimilarity: float  # 0.0 (identical structure) .. 1.0 (completely changed)
    edge_gain: float           # 0.0 .. 1.0 increase in strong interior edges
    score: float               # combined [0.0 .. 1.0] change score
    items_detected: bool


def _normalize_luminance(crop_bgr: np.ndarray, size: int = 128) -> np.ndarray:
    resized = cv2.resize(crop_bgr, (size, size), interpolation=cv2.INTER_AREA)
    lab = cv2.cvtColor(resized, cv2.COLOR_BGR2LAB)
    l_chan = lab[:, :, 0]
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(4, 4))
    norm_l = clahe.apply(l_chan)
    return cv2.GaussianBlur(norm_l, (5, 5), 0).astype(np.float32)


def _edge_density(norm_l: np.ndarray, mask: np.ndarray) -> float:
    gx = cv2.Sobel(norm_l, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(norm_l, cv2.CV_32F, 0, 1, ksize=3)
    mag = cv2.magnitude(gx, gy)
    valid = mask > 0
    if not np.any(valid):
        return 0.0
    # Count pixels with crisp structural edges (dishes, rims, trays)
    return float(np.mean(mag[valid] > 38.0))


def _masked_zncc(a: np.ndarray, b: np.ndarray, mask: np.ndarray) -> float:
    valid = mask > 0
    va = a[valid]
    vb = b[valid]
    if va.size < 16:
        return 1.0
    va = va - float(va.mean())
    vb = vb - float(vb.mean())
    denom = float(np.linalg.norm(va) * np.linalg.norm(vb))
    if denom < 1e-5:
        # Both surfaces are nearly uniform (e.g., blank bare tabletop)
        std_diff = abs(float(va.std()) - float(vb.std()))
        return 1.0 if std_diff < 4.0 else 0.0
    corr = float(np.dot(va, vb) / denom)
    return max(-1.0, min(1.0, corr))


def _crop_mask_for_polygon(
    frame_shape: tuple[int, int],
    table_outline: Sequence[Point2D],
    size: int = 128,
    padding: float = 0.04,
) -> np.ndarray:
    h, w = frame_shape
    x1, y1, x2, y2 = polygon_to_bbox(table_outline)
    px1 = max(0, int(round((x1 - padding) * w)))
    py1 = max(0, int(round((y1 - padding) * h)))
    px2 = min(w, int(round((x2 + padding) * w)))
    py2 = min(h, int(round((y2 + padding) * h)))
    cw = max(1, px2 - px1)
    ch = max(1, py2 - py1)

    pts = denormalize_polygon(table_outline, w, h)
    pts[:, 0] = np.clip(pts[:, 0] - px1, 0, cw - 1)
    pts[:, 1] = np.clip(pts[:, 1] - py1, 0, ch - 1)

    raw_mask = np.zeros((ch, cw), dtype=np.uint8)
    cv2.fillPoly(raw_mask, [pts], 1)
    # Erode slightly to ignore noisy table border pixels
    kernel = np.ones((3, 3), dtype=np.uint8)
    eroded = cv2.erode(raw_mask, kernel, iterations=1)
    if eroded.sum() > 0:
        raw_mask = eroded
    return cv2.resize(raw_mask, (size, size), interpolation=cv2.INTER_NEAREST)


class TabletopChangeScorer:
    """Stores clean tabletop references per table_id and scores live structural change."""

    def __init__(
        self,
        size: int = 128,
        change_threshold: float = 0.28,
    ) -> None:
        self.size = size
        self.change_threshold = change_threshold
        self._ref_lum: dict[str, np.ndarray] = {}
        self._ref_edge: dict[str, float] = {}
        self._masks: dict[str, np.ndarray] = {}

    def register_reference_crop(
        self,
        table_id: str,
        ref_crop_bgr: np.ndarray,
        mask: np.ndarray | None = None,
    ) -> None:
        norm_l = _normalize_luminance(ref_crop_bgr, size=self.size)
        if mask is None:
            m = np.ones((self.size, self.size), dtype=np.uint8)
        else:
            m = cv2.resize(mask, (self.size, self.size), interpolation=cv2.INTER_NEAREST)
        self._ref_lum[table_id] = norm_l
        self._masks[table_id] = m
        self._ref_edge[table_id] = _edge_density(norm_l, m)

    def register_reference_frame(
        self,
        table_id: str,
        frame_bgr: np.ndarray,
        table_outline: Sequence[Point2D],
    ) -> None:
        crop = crop_tabletop(frame_bgr, table_outline, padding=0.04)
        mask = _crop_mask_for_polygon(
            (frame_bgr.shape[0], frame_bgr.shape[1]), table_outline, size=self.size
        )
        self.register_reference_crop(table_id, crop, mask=mask)

    def has_reference(self, table_id: str) -> bool:
        return table_id in self._ref_lum

    def score_crop(self, table_id: str, live_crop_bgr: np.ndarray) -> TabletopChangeResult:
        if table_id not in self._ref_lum:
            raise KeyError(f"No clean reference registered for table_id={table_id}")
        mask = self._masks[table_id]
        ref_l = self._ref_lum[table_id]
        live_l = _normalize_luminance(live_crop_bgr, size=self.size)

        zncc = _masked_zncc(live_l, ref_l, mask)
        # Map correlation [1..-1] -> dissimilarity [0..1]
        dissim = max(0.0, min(1.0, (1.0 - zncc) * 0.5))

        live_edge = _edge_density(live_l, mask)
        edge_gain = max(0.0, min(1.0, (live_edge - self._ref_edge[table_id]) * 3.0))

        # Both structural change and new edges contribute; pure brightness change yields ~0
        score = float(min(1.0, 0.65 * dissim + 0.35 * edge_gain))
        return TabletopChangeResult(
            zncc_dissimilarity=round(dissim, 4),
            edge_gain=round(edge_gain, 4),
            score=round(score, 4),
            items_detected=(score >= self.change_threshold),
        )

    def score_frame(
        self,
        table_id: str,
        frame_bgr: np.ndarray,
        table_outline: Sequence[Point2D],
    ) -> TabletopChangeResult:
        crop = crop_tabletop(frame_bgr, table_outline, padding=0.04)
        return self.score_crop(table_id, crop)
