"""Baseline evaluation harness (Task 3).

Compares COCO YOLO (people + dishes) against the Clean Table model on:
1. The frozen test split (ground-truth table bounding boxes & 3-class labels).
2. Reserved fixed-camera evaluation clips (runtime FPS, unknown share, emitted events).
"""

from __future__ import annotations

import json
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from sklearn.metrics import classification_report, confusion_matrix, f1_score

from delever_vision.config import CameraConfig
from delever_vision.dataset_prep import UNIFIED_CLASSES, verify_frozen_test_manifest
from delever_vision.detector import (
    COCO_DISH_CLASSES,
    COCO_PERSON_CLASS,
    BaseTableDetector,
    CleanTableModelDetector,
    CocoYoloTableDetector,
    DecoupledTableClassifierDetector,
    HybridCctvTableDetector,
    TableCropClassifierDetector,
    crop_normalized_box,
)
from delever_vision.geometry import bbox_intersection_area, bbox_iou
from delever_vision.pipeline import run_video_pipeline


def _yolo_box_to_xyxy(cx: float, cy: float, bw: float, bh: float) -> tuple[float, float, float, float]:
    return (
        max(0.0, cx - bw / 2.0),
        max(0.0, cy - bh / 2.0),
        min(1.0, cx + bw / 2.0),
        min(1.0, cy + bh / 2.0),
    )


def _predict_box_state_coco(
    gt_box: tuple[float, float, float, float],
    detections: list[Any],
) -> str:
    """Heuristic zero-shot COCO baseline for a table box: person -> occupied, dish -> dirty, else clear."""
    # Expand vertically/horizontally slightly to catch people seated at the table edge
    gx1, gy1, gx2, gy2 = gt_box
    gw, gh = gx2 - gx1, gy2 - gy1
    seat_box = (
        max(0.0, gx1 - 0.25 * gw),
        max(0.0, gy1 - 0.35 * gh),
        min(1.0, gx2 + 0.25 * gw),
        min(1.0, gy2 + 0.20 * gh),
    )

    person_hit = False
    dish_hit = False
    for d in detections:
        if d.class_id == COCO_PERSON_CLASS:
            inter = bbox_intersection_area(d.box_norm, seat_box)
            gt_area = max(1e-6, (gx2 - gx1) * (gy2 - gy1))
            if inter / gt_area >= 0.15 or bbox_iou(d.box_norm, seat_box) >= 0.12:
                person_hit = True
        elif d.class_id in COCO_DISH_CLASSES:
            dx1, dy1, dx2, dy2 = d.box_norm
            cx, cy = 0.5 * (dx1 + dx2), 0.5 * (dy1 + dy2)
            if gx1 <= cx <= gx2 and gy1 <= cy <= gy2:
                dish_hit = True
            elif bbox_iou(d.box_norm, gt_box) >= 0.05:
                dish_hit = True

    if person_hit:
        return "occupied"
    if dish_hit:
        return "dirty"
    return "clear"


def _predict_box_state_clean_table(
    gt_box: tuple[float, float, float, float],
    detections: list[Any],
    iou_threshold: float = 0.25,
) -> str:
    best_label = "unknown"
    best_iou = 0.0
    for d in detections:
        if d.label not in {"occupied", "clear", "dirty"}:
            continue
        iou = bbox_iou(d.box_norm, gt_box)
        if iou >= iou_threshold and iou > best_iou:
            best_iou = iou
            best_label = d.label
    return best_label


def evaluate_on_frozen_test_split(
    prepared_dir: Path,
    detectors: list[BaseTableDetector],
    *,
    max_images: int | None = None,
) -> dict[str, Any]:
    """Evaluate baseline detectors on every ground-truth table in the frozen test split."""
    verify_frozen_test_manifest(prepared_dir)
    manifest = json.loads((prepared_dir / "frozen_test_manifest.json").read_text(encoding="utf-8"))
    entries = manifest["entries"]
    if max_images is not None:
        entries = entries[:max_images]

    results: dict[str, Any] = {}
    for det in detectors:
        y_true: list[str] = []
        y_pred: list[str] = []
        infer_ms: list[float] = []
        unknown_count = 0

        for entry in entries:
            img_path = prepared_dir / entry["image"]
            lbl_path = prepared_dir / entry["label"]
            frame = cv2.imread(str(img_path))
            if frame is None:
                continue

            t0 = time.perf_counter()
            raw_dets: list[Any] = []
            if isinstance(det, (CocoYoloTableDetector, CleanTableModelDetector)):
                raw_dets = det.run_raw_detections(frame)
            elif not isinstance(
                det,
                (TableCropClassifierDetector, DecoupledTableClassifierDetector, HybridCctvTableDetector),
            ):
                raise TypeError(f"Unsupported detector type for image eval: {type(det)}")

            for line in lbl_path.read_text(encoding="utf-8").splitlines():
                parts = line.strip().split()
                if len(parts) < 5:
                    continue
                gt_cls = UNIFIED_CLASSES[int(parts[0])]
                gt_box = _yolo_box_to_xyxy(
                    float(parts[1]), float(parts[2]), float(parts[3]), float(parts[4])
                )
                if isinstance(det, CocoYoloTableDetector):
                    pred_cls = _predict_box_state_coco(gt_box, raw_dets)
                elif isinstance(det, CleanTableModelDetector):
                    pred_cls = _predict_box_state_clean_table(gt_box, raw_dets)
                elif isinstance(det, TableCropClassifierDetector):
                    crop = crop_normalized_box(frame, gt_box, context_pad=det.context_pad)
                    pred_cls, _, _ = det.classify_crop(crop)
                elif isinstance(det, HybridCctvTableDetector):
                    wide = crop_normalized_box(frame, gt_box, context_pad=det.occ_context_pad)
                    tight = crop_normalized_box(frame, gt_box, context_pad=det.tabletop_context_pad)
                    pred_cls, _, _ = det.classify_table_crops(wide, tight)
                else:
                    wide = crop_normalized_box(frame, gt_box, context_pad=det.occ_context_pad)
                    tight = crop_normalized_box(frame, gt_box, context_pad=det.dirty_context_pad)
                    pred_cls, _, _ = det.classify_table_crops(wide, tight)
                y_true.append(gt_cls)
                y_pred.append(pred_cls)
                if pred_cls == "unknown":
                    unknown_count += 1
            infer_ms.append((time.perf_counter() - t0) * 1000.0)

        known_pairs = [(t, p) for t, p in zip(y_true, y_pred) if p != "unknown"]
        known_true = [t for t, _ in known_pairs]
        known_pred = [p for _, p in known_pairs]

        macro_f1_all = float(
            f1_score(y_true, y_pred, labels=UNIFIED_CLASSES, average="macro", zero_division=0)
        )
        macro_f1_known = (
            float(
                f1_score(
                    known_true,
                    known_pred,
                    labels=UNIFIED_CLASSES,
                    average="macro",
                    zero_division=0,
                )
            )
            if known_pairs
            else 0.0
        )
        report_dict = classification_report(
            y_true,
            y_pred,
            labels=UNIFIED_CLASSES,
            output_dict=True,
            zero_division=0,
        )
        cm_labels = [*UNIFIED_CLASSES, "unknown"]
        cm = confusion_matrix(y_true, y_pred, labels=cm_labels).tolist()

        results[det.name] = {
            "images_evaluated": len(entries),
            "tables_evaluated": len(y_true),
            "unknown_predictions": unknown_count,
            "unknown_rate": round(unknown_count / max(1, len(y_true)), 4),
            "macro_f1_including_missed": round(macro_f1_all, 4),
            "macro_f1_known_only": round(macro_f1_known, 4),
            "mean_infer_ms": round(float(np.mean(infer_ms)) if infer_ms else 0.0, 2),
            "per_class": {
                cls: {
                    "precision": round(report_dict[cls]["precision"], 4),
                    "recall": round(report_dict[cls]["recall"], 4),
                    "f1": round(report_dict[cls]["f1-score"], 4),
                    "support": int(report_dict[cls]["support"]),
                }
                for cls in UNIFIED_CLASSES
            },
            "confusion_matrix_labels": cm_labels,
            "confusion_matrix": cm,
        }

    return results


def evaluate_on_reserved_clips(
    clip_configs: list[tuple[Path, CameraConfig]],
    detectors: list[BaseTableDetector],
    output_dir: Path,
) -> dict[str, list[dict[str, Any]]]:
    """Run each baseline detector on reserved evaluation clips and summarize behavior."""
    output_dir.mkdir(parents=True, exist_ok=True)
    summary: dict[str, list[dict[str, Any]]] = {}

    for det in detectors:
        det_rows: list[dict[str, Any]] = []
        for video_path, cam_cfg in clip_configs:
            run_id = f"baseline_{det.name}_{cam_cfg.clip_id}"
            events_path = output_dir / f"{run_id}_events.jsonl"
            events, stats = run_video_pipeline(
                video_path=video_path,
                camera_config=cam_cfg,
                detector=det,
                run_id=run_id,
                output_events_path=events_path,
            )
            row = asdict(stats)
            row["events_path"] = str(events_path.as_posix())
            row["incidents_opened"] = sum(1 for e in events if e.type == "cleaning_opened")
            row["incidents_resolved"] = sum(1 for e in events if e.type == "cleaning_resolved")
            row["reviews_needed"] = sum(1 for e in events if e.type == "review_needed")
            det_rows.append(row)
        summary[det.name] = det_rows

    return summary
