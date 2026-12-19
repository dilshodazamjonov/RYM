"""Tests for lighting-invariant TabletopChangeScorer and DecoupledTableClassifierDetector."""

from __future__ import annotations

import cv2
import numpy as np

from delever_vision.detector import DecoupledTableClassifierDetector
from delever_vision.tabletop_change import TabletopChangeScorer


def _make_wood_tabletop(seed: int = 7) -> np.ndarray:
    """Create a realistic textured wooden tabletop crop (160x160 BGR)."""
    rng = np.random.default_rng(seed)
    base = np.zeros((160, 160, 3), dtype=np.uint8)
    base[:, :] = (95, 130, 165)  # warm wood BGR
    # Subtle wood grain stripes
    for y in range(0, 160, 4):
        delta = int(rng.integers(-6, 7))
        base[y : y + 4, :] = np.clip(base[y : y + 4, :].astype(np.int16) + delta, 0, 255)
    return cv2.GaussianBlur(base, (3, 3), 0)


def test_tabletop_change_scorer_ignores_lighting_shifts_and_catches_dishes() -> None:
    ref = _make_wood_tabletop()
    scorer = TabletopChangeScorer(size=128, change_threshold=0.28)
    scorer.register_reference_crop("T01", ref)

    # Strong sunlight / cloud shifts (+45 brightness, -45 brightness, 1.25x contrast)
    bright = np.clip(ref.astype(np.float32) + 45.0, 0, 255).astype(np.uint8)
    dark = np.clip(ref.astype(np.float32) - 45.0, 0, 255).astype(np.uint8)
    contrast = np.clip(ref.astype(np.float32) * 1.25, 0, 255).astype(np.uint8)

    assert scorer.score_crop("T01", ref).items_detected is False
    assert scorer.score_crop("T01", bright).items_detected is False
    assert scorer.score_crop("T01", dark).items_detected is False
    assert scorer.score_crop("T01", contrast).items_detected is False

    # Place a white plate + dark cup/tray on the empty tabletop
    dirty = ref.copy()
    cv2.rectangle(dirty, (25, 35), (95, 105), (55, 45, 50), -1)  # brown tray
    cv2.circle(dirty, (60, 70), 22, (240, 240, 240), -1)         # white plate
    cv2.circle(dirty, (118, 92), 14, (30, 30, 35), -1)           # dark coffee cup

    res = scorer.score_crop("T01", dirty)
    assert res.items_detected is True
    assert res.score >= 0.28


def test_decoupled_classifier_routes_occupied_clear_dirty_unknown_and_change_boost() -> None:
    ref = _make_wood_tabletop()
    dirty_crop = ref.copy()
    cv2.rectangle(dirty_crop, (25, 35), (95, 105), (55, 45, 50), -1)
    cv2.circle(dirty_crop, (60, 70), 22, (240, 240, 240), -1)

    scorer = TabletopChangeScorer(size=128, change_threshold=0.28)
    scorer.register_reference_crop("T01", ref)

    # 1. Stage 1 says occupied -> returns occupied immediately
    det_occ = DecoupledTableClassifierDetector(
        occ_predictor=lambda _: {"occupied": 0.92, "unoccupied": 0.08},
        dirty_predictor=lambda _: {"clear": 0.99, "dirty": 0.01},
    )
    lbl, conf, _ = det_occ.classify_table_crops(ref, ref)
    assert lbl == "occupied" and conf >= 0.90

    # 2. Stage 1 says unoccupied + Stage 2 says clear -> clear
    det_clear = DecoupledTableClassifierDetector(
        occ_predictor=lambda _: {"occupied": 0.10, "unoccupied": 0.90},
        dirty_predictor=lambda _: {"clear": 0.88, "dirty": 0.12},
        change_scorer=scorer,
    )
    lbl, _, _ = det_clear.classify_table_crops(ref, ref, table_id="T01")
    assert lbl == "clear"

    # 3. Stage 1 says unoccupied + Stage 2 says dirty -> dirty (cannot be swallowed by occupied!)
    det_dirty = DecoupledTableClassifierDetector(
        occ_predictor=lambda _: {"occupied": 0.15, "unoccupied": 0.85},
        dirty_predictor=lambda _: {"clear": 0.30, "dirty": 0.70},
    )
    lbl, _, _ = det_dirty.classify_table_crops(dirty_crop, dirty_crop)
    assert lbl == "dirty"

    # 4. Borderline Stage 2 (p_dirty=0.28) boosted by strong fixed-camera tabletop change -> dirty
    det_boost = DecoupledTableClassifierDetector(
        occ_predictor=lambda _: {"occupied": 0.12, "unoccupied": 0.88},
        dirty_predictor=lambda _: {"clear": 0.72, "dirty": 0.28},
        change_scorer=scorer,
    )
    lbl, _, details = det_boost.classify_table_crops(dirty_crop, dirty_crop, table_id="T01")
    assert lbl == "dirty"
    assert details["change_score"] >= 0.28

    # 5. Ambiguous Stage 1 (0.51 vs 0.49 < min_conf_threshold=0.55) -> unknown
    det_unk = DecoupledTableClassifierDetector(
        occ_predictor=lambda _: {"occupied": 0.51, "unoccupied": 0.49},
        dirty_predictor=lambda _: {"clear": 0.90, "dirty": 0.10},
    )
    lbl, _, _ = det_unk.classify_table_crops(ref, ref)
    assert lbl == "unknown"
