"""Baseline CV detectors for fixed-camera table monitoring.

Provides two baselines before any fine-tuning:
1. CocoYoloTableDetector: COCO-pretrained YOLO11 for people + dishes/tableware.
2. CleanTableModelDetector: Clean Table v4 model (local YOLO weights or Roboflow API).
"""

from __future__ import annotations

import os
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from delever_vision.config import CameraConfig, TableConfig
from delever_vision.geometry import (
    bbox_iou,
    box_overlap_with_polygon_ratio,
    point_in_polygon,
    polygon_to_bbox,
)
from delever_vision.state_machine import TableObservation
from delever_vision.tabletop_change import TabletopChangeScorer


# COCO class IDs relevant to dining-room table monitoring
COCO_PERSON_CLASS = 0
COCO_DISH_CLASSES: frozenset[int] = frozenset(
    {
        39,  # bottle
        40,  # wine glass
        41,  # cup
        42,  # fork
        43,  # knife
        44,  # spoon
        45,  # bowl
        46,  # banana
        47,  # apple
        48,  # sandwich
        49,  # orange
        50,  # broccoli
        51,  # carrot
        52,  # hot dog
        53,  # pizza
        54,  # donut
        55,  # cake
    }
)


@dataclass(frozen=True)
class Detection:
    """Normalized [0..1] detection box."""

    label: str
    class_id: int
    confidence: float
    box_norm: tuple[float, float, float, float]  # (x1, y1, x2, y2)


def is_frame_healthy(frame: np.ndarray | None) -> tuple[bool, float]:
    """Quick frame-health check to detect black/corrupt/blank camera dropouts."""
    if frame is None or frame.size == 0:
        return False, 0.0
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame
    std = float(gray.std())
    mean = float(gray.mean())
    # Nearly uniform black/gray/white frames indicate camera loss or blank signal
    if std < 3.5 or mean < 4.0:
        return False, 0.0
    # Slight confidence penalty for severely dark or blown-out frames
    if mean < 18.0 or mean > 245.0:
        return True, 0.30
    return True, 1.0


class BaseTableDetector(ABC):
    """Abstract detector mapping a video frame + CameraConfig to per-table observations."""

    name: str = "base"

    @abstractmethod
    def detect_frame(
        self,
        frame: np.ndarray | None,
        ts_ms: int,
        camera_config: CameraConfig,
    ) -> tuple[dict[str, TableObservation], list[Detection]]:
        """Run inference and produce one TableObservation per table_id."""


class CocoYoloTableDetector(BaseTableDetector):
    """Baseline 1: COCO-pretrained YOLO11 detecting people (seat zones) and dishes (tabletop)."""

    name = "coco_yolo11"

    def __init__(
        self,
        weights: str = "yolo11n.pt",
        person_conf: float = 0.30,
        dish_conf: float = 0.20,
        imgsz: int = 640,
        device: str | None = None,
        change_scorer: TabletopChangeScorer | None = None,
        tableware_weights: str | Path | None = None,
        tableware_conf: float = 0.45,
        tableware_imgsz: int = 320,
        reference_gate_min_change: float = 0.16,
    ) -> None:
        from ultralytics import YOLO

        self.weights = weights
        self.name = f"coco_{Path(weights).stem}"
        self.model = YOLO(weights)
        self.person_conf = person_conf
        self.dish_conf = dish_conf
        self.imgsz = imgsz
        self.device = device
        self.change_scorer = change_scorer
        self.reference_gate_min_change = reference_gate_min_change
        self._target_classes = sorted({COCO_PERSON_CLASS, *COCO_DISH_CLASSES})
        self.tableware_conf = tableware_conf
        self.tableware_imgsz = tableware_imgsz
        self._tableware_model = None
        if tableware_weights is not None and Path(tableware_weights).exists():
            self._tableware_model = YOLO(str(tableware_weights))
            self.name = f"cctv_live_{Path(weights).stem}"

    def run_raw_detections(self, frame: np.ndarray) -> list[Detection]:
        h, w = frame.shape[:2]
        min_conf = min(self.person_conf, self.dish_conf)
        results = self.model.predict(
            frame,
            conf=min_conf,
            classes=self._target_classes,
            imgsz=self.imgsz,
            device=self.device,
            verbose=False,
        )
        detections: list[Detection] = []
        if not results:
            return detections
        res = results[0]
        names = res.names or {}
        if res.boxes is None:
            return detections

        xyxyn = res.boxes.xyxyn.cpu().numpy()
        confs = res.boxes.conf.cpu().numpy()
        clss = res.boxes.cls.cpu().numpy().astype(int)

        for box, conf, cls_id in zip(xyxyn, confs, clss):
            if cls_id == COCO_PERSON_CLASS and conf < self.person_conf:
                continue
            if cls_id in COCO_DISH_CLASSES and conf < self.dish_conf:
                continue
            detections.append(
                Detection(
                    label=str(names.get(cls_id, cls_id)),
                    class_id=int(cls_id),
                    confidence=float(conf),
                    box_norm=(
                        float(max(0.0, min(1.0, box[0]))),
                        float(max(0.0, min(1.0, box[1]))),
                        float(max(0.0, min(1.0, box[2]))),
                        float(max(0.0, min(1.0, box[3]))),
                    ),
                )
            )
        return detections

    def detect_frame(
        self,
        frame: np.ndarray | None,
        ts_ms: int,
        camera_config: CameraConfig,
    ) -> tuple[dict[str, TableObservation], list[Detection]]:
        ok, frame_quality = is_frame_healthy(frame)
        if not ok or frame is None:
            return (
                {
                    t.table_id: TableObservation(
                        ts_ms=ts_ms, frame_ok=False, confidence=0.0, occlusion_ratio=1.0
                    )
                    for t in camera_config.tables
                },
                [],
            )

        detections = self.run_raw_detections(frame)
        people = [d for d in detections if d.class_id == COCO_PERSON_CLASS]
        dishes = [d for d in detections if d.class_id in COCO_DISH_CLASSES]

        observations: dict[str, TableObservation] = {}
        for table in camera_config.tables:
            observations[table.table_id] = self._observe_table(
                table, ts_ms, people, dishes, frame_quality, frame=frame
            )
        return observations, detections

    def _observe_table(
        self,
        table: TableConfig,
        ts_ms: int,
        people: list[Detection],
        dishes: list[Detection],
        frame_quality: float,
        frame: np.ndarray | None = None,
    ) -> TableObservation:
        seated_confs: list[float] = []
        person_in_area = False
        max_tabletop_occlusion = 0.0

        table_box = polygon_to_bbox(table.table_outline)
        expanded_table_box = (
            max(0.0, table_box[0] - 0.04),
            max(0.0, table_box[1] - 0.04),
            min(1.0, table_box[2] + 0.04),
            min(1.0, table_box[3] + 0.04),
        )

        for p in people:
            px1, py1, px2, py2 = p.box_norm
            # Anchor near hips/lower torso (more stable for seated guests than feet)
            anchor_x = 0.5 * (px1 + px2)
            anchor_y = py1 + 0.70 * (py2 - py1)
            box_w = max(1e-6, px2 - px1)
            box_h = max(1e-6, py2 - py1)
            aspect = box_h / box_w

            # Check overlap with tabletop (waiter passing or leaning over table)
            _, tabletop_cov = box_overlap_with_polygon_ratio(p.box_norm, table.table_outline)
            if tabletop_cov > 0.05 or bbox_iou(p.box_norm, expanded_table_box) > 0.02:
                person_in_area = True

            # Only treat large standing/foreground person covering the tabletop as occlusion
            if tabletop_cov > max_tabletop_occlusion and aspect > 1.35:
                max_tabletop_occlusion = tabletop_cov

            # Check seat zones for seated guests (with ground-plane perspective depth guard
            # so tall foreground passersby walking in front of a background table never
            # trigger that background table as occupied).
            in_seat = False
            if table.seat_zones:
                for sz in table.seat_zones:
                    sz_box = polygon_to_bbox(sz.polygon)
                    sz_y2 = sz_box[3]
                    # Foreground passerby whose feet (py2) are far closer to camera than the chair
                    if py2 > sz_y2 + 0.10:
                        continue
                    if point_in_polygon(anchor_x, anchor_y, sz.polygon):
                        in_seat = True
                        break
                    frac_box, frac_seat = box_overlap_with_polygon_ratio(
                        p.box_norm, sz.polygon
                    )
                    if frac_box >= 0.35 or (frac_box >= 0.22 and frac_seat >= 0.40):
                        in_seat = True
                        break
            else:
                # Fallback if no seat zones configured: check expanded tabletop area
                if py2 <= expanded_table_box[3] + 0.15 and bbox_iou(p.box_norm, expanded_table_box) >= 0.15:
                    in_seat = True

            if in_seat:
                person_in_area = True
                # Seated people typically have lower aspect ratio or clear seat overlap;
                # passing waiters are filtered further by state-machine min duration.
                seated_confs.append(p.confidence)

        # Match dish detections onto the tabletop polygon
        dish_confs: list[float] = []
        for d in dishes:
            dx1, dy1, dx2, dy2 = d.box_norm
            cx = 0.5 * (dx1 + dx2)
            cy = 0.5 * (dy1 + dy2)
            if point_in_polygon(cx, cy, table.table_outline):
                dish_confs.append(d.confidence)
                continue
            frac_box, _ = box_overlap_with_polygon_ratio(d.box_norm, table.table_outline)
            if frac_box >= 0.35:
                dish_confs.append(d.confidence)

        seated_present = len(seated_confs) > 0
        items_present = False
        change_conf: float | None = None

        # Only evaluate tabletop cleanliness when table is unoccupied & dirty monitoring is enabled
        if not seated_present and getattr(table, "monitor_dirty", True):
            has_ref = (
                frame is not None
                and self.change_scorer is not None
                and self.change_scorer.has_reference(table.table_id)
            )
            ref_score: float | None = None
            ref_changed_strongly = False
            if has_ref and frame is not None and self.change_scorer is not None:
                chg = self.change_scorer.score_frame(table.table_id, frame, table.table_outline)
                ref_score = chg.score
                ref_changed_strongly = chg.items_detected

            # Clean-reference gating: if the tabletop matches its clean reference
            # (score < reference_gate_min_change), suppress permanent-fixture false positives
            # (e.g. napkin caddies, salt shakers, condiment baskets).
            surface_matches_clean_ref = (
                ref_score is not None and ref_score < self.reference_gate_min_change
            )

            if ref_changed_strongly and ref_score is not None:
                items_present = True
                change_conf = min(0.95, max(0.60, ref_score + 0.25))
            elif not surface_matches_clean_ref:
                if dish_confs:
                    items_present = True
                    change_conf = float(np.mean(dish_confs))
                elif frame is not None and self._tableware_model is not None:
                    tight_crop = crop_normalized_box(frame, table_box, context_pad=0.05)
                    if tight_crop.size > 0:
                        tw_res = self._tableware_model.predict(
                            tight_crop,
                            conf=self.tableware_conf,
                            imgsz=self.tableware_imgsz,
                            device=self.device,
                            verbose=False,
                        )
                        if tw_res and tw_res[0].boxes is not None and len(tw_res[0].boxes) > 0:
                            tw_confs = tw_res[0].boxes.conf.cpu().numpy()
                            max_tw = float(np.max(tw_confs))
                            if max_tw >= self.tableware_conf:
                                items_present = True
                                change_conf = min(0.95, max_tw)

        if seated_present:
            # A seated guest leaning slightly over their own table is normal, not camera occlusion
            effective_occlusion = min(max_tabletop_occlusion, 0.30)
            conf = float(np.mean(seated_confs)) * frame_quality
        elif items_present:
            effective_occlusion = max_tabletop_occlusion
            base_conf = change_conf if change_conf is not None else (float(np.mean(dish_confs)) if dish_confs else 0.70)
            conf = base_conf * frame_quality
        else:
            effective_occlusion = max_tabletop_occlusion
            conf = 0.85 * frame_quality

        return TableObservation(
            ts_ms=ts_ms,
            frame_ok=True,
            occlusion_ratio=float(min(1.0, effective_occlusion)),
            confidence=float(min(1.0, max(0.0, conf))),
            seated_person_present=seated_present,
            person_in_table_area=person_in_area,
            items_present=items_present,
        )


def normalize_table_class_name(raw_name: str) -> str | None:
    """Map Clean Table / Restaurant FOH class names to unified labels."""
    key = raw_name.strip().lower().replace("-", "_").replace(" ", "_")
    if key in {"occupied", "table_occupied", "occupied_table"}:
        return "occupied"
    if key in {"unoccupied_clean", "clean", "clear", "table_clean", "table_unoccupied", "empty", "clean_table"}:
        return "clear"
    if key in {"unoccupied_dirty", "dirty", "uncleared", "table_dirty", "dirty_table", "messy"}:
        return "dirty"
    return None


class CleanTableModelDetector(BaseTableDetector):
    """Baseline 2: Clean Table v4 model via local YOLO weights or Roboflow Inference API."""

    name = "clean_table_v4"

    def __init__(
        self,
        weights: str | Path | None = None,
        roboflow_model_id: str = "rohith-vr9nb/clean-table/4",
        roboflow_api_key: str | None = None,
        conf_threshold: float = 0.25,
        imgsz: int = 640,
        device: str | None = None,
    ) -> None:
        self.weights = str(weights) if weights else None
        self.roboflow_model_id = roboflow_model_id
        self.roboflow_api_key = roboflow_api_key or os.environ.get("ROBOFLOW_API_KEY")
        self.conf_threshold = conf_threshold
        self.imgsz = imgsz
        self.device = device
        self._yolo_model: Any = None
        self._rf_model: Any = None

        if self.weights:
            from ultralytics import YOLO

            self._yolo_model = YOLO(self.weights)
            self.name = f"clean_table_{Path(self.weights).stem}"
        elif self.roboflow_api_key:
            from roboflow import Roboflow

            workspace, project, version = roboflow_model_id.split("/")
            rf = Roboflow(api_key=self.roboflow_api_key)
            self._rf_model = rf.workspace(workspace).project(project).version(int(version)).model
            self.name = f"roboflow_{project}_v{version}"
        else:
            raise ValueError(
                "CleanTableModelDetector requires either local `weights` or `ROBOFLOW_API_KEY`."
            )

    def run_raw_detections(self, frame: np.ndarray) -> list[Detection]:
        h, w = frame.shape[:2]
        detections: list[Detection] = []
        if self._yolo_model is not None:
            results = self._yolo_model.predict(
                frame,
                conf=self.conf_threshold,
                imgsz=self.imgsz,
                device=self.device,
                verbose=False,
            )
            if not results or results[0].boxes is None:
                return detections
            res = results[0]
            names = res.names or {}
            xyxyn = res.boxes.xyxyn.cpu().numpy()
            confs = res.boxes.conf.cpu().numpy()
            clss = res.boxes.cls.cpu().numpy().astype(int)
            for box, conf, cls_id in zip(xyxyn, confs, clss):
                raw_label = str(names.get(cls_id, cls_id))
                norm_label = normalize_table_class_name(raw_label) or raw_label
                detections.append(
                    Detection(
                        label=norm_label,
                        class_id=int(cls_id),
                        confidence=float(conf),
                        box_norm=(
                            float(max(0.0, min(1.0, box[0]))),
                            float(max(0.0, min(1.0, box[1]))),
                            float(max(0.0, min(1.0, box[2]))),
                            float(max(0.0, min(1.0, box[3]))),
                        ),
                    )
                )
            return detections

        # Roboflow hosted inference API fallback
        import tempfile

        with tempfile.NamedTemporaryFile(suffix=".jpg", delete=False) as tmp:
            tmp_path = tmp.name
        try:
            cv2.imwrite(tmp_path, frame)
            pred = self._rf_model.predict(
                tmp_path, confidence=int(round(self.conf_threshold * 100))
            ).json()
        finally:
            Path(tmp_path).unlink(missing_ok=True)

        for p in pred.get("predictions", []):
            cx, cy = float(p["x"]) / w, float(p["y"]) / h
            bw, bh = float(p["width"]) / w, float(p["height"]) / h
            raw_label = str(p.get("class", "unknown"))
            norm_label = normalize_table_class_name(raw_label) or raw_label
            detections.append(
                Detection(
                    label=norm_label,
                    class_id=int(p.get("class_id", -1)),
                    confidence=float(p.get("confidence", 0.0)),
                    box_norm=(
                        max(0.0, cx - bw / 2),
                        max(0.0, cy - bh / 2),
                        min(1.0, cx + bw / 2),
                        min(1.0, cy + bh / 2),
                    ),
                )
            )
        return detections

    def detect_frame(
        self,
        frame: np.ndarray | None,
        ts_ms: int,
        camera_config: CameraConfig,
    ) -> tuple[dict[str, TableObservation], list[Detection]]:
        ok, frame_quality = is_frame_healthy(frame)
        if not ok or frame is None:
            return (
                {
                    t.table_id: TableObservation(
                        ts_ms=ts_ms, frame_ok=False, confidence=0.0, occlusion_ratio=1.0
                    )
                    for t in camera_config.tables
                },
                [],
            )

        detections = self.run_raw_detections(frame)
        observations: dict[str, TableObservation] = {}
        for table in camera_config.tables:
            # Match against union of tabletop and seat zones since table-state detectors
            # predict full table+chair regions rather than bare tabletops only.
            all_pts = list(table.table_outline)
            for sz in table.seat_zones:
                all_pts.extend(sz.polygon)
            union_box = polygon_to_bbox(all_pts)
            table_box = polygon_to_bbox(table.table_outline)

            best_det: Detection | None = None
            best_score = 0.0
            for d in detections:
                if d.label not in {"occupied", "clear", "dirty"}:
                    continue
                score = max(bbox_iou(d.box_norm, table_box), bbox_iou(d.box_norm, union_box))
                if score > best_score:
                    best_score = score
                    best_det = d

            if best_det is None or best_score < 0.15:
                # No confident table match -> low confidence triggers unknown
                observations[table.table_id] = TableObservation(
                    ts_ms=ts_ms,
                    frame_ok=True,
                    occlusion_ratio=0.0,
                    confidence=0.15 * frame_quality,
                    seated_person_present=False,
                    person_in_table_area=False,
                    items_present=False,
                )
                continue

            observations[table.table_id] = TableObservation(
                ts_ms=ts_ms,
                frame_ok=True,
                occlusion_ratio=0.0,
                confidence=best_det.confidence * frame_quality,
                seated_person_present=(best_det.label == "occupied"),
                person_in_table_area=(best_det.label == "occupied"),
                items_present=(best_det.label == "dirty"),
            )
        return observations, detections


def crop_normalized_box(
    frame: np.ndarray,
    box_norm: tuple[float, float, float, float],
    context_pad: float = 0.15,
) -> np.ndarray:
    """Crop a normalized (x1, y1, x2, y2) box with relative context padding."""
    h, w = frame.shape[:2]
    x1, y1, x2, y2 = box_norm
    bw, bh = max(1e-4, x2 - x1), max(1e-4, y2 - y1)
    px1 = max(0, int(round((x1 - context_pad * bw) * w)))
    py1 = max(0, int(round((y1 - context_pad * bh) * h)))
    px2 = min(w, int(round((x2 + context_pad * bw) * w)))
    py2 = min(h, int(round((y2 + context_pad * bh) * h)))
    if px2 <= px1 or py2 <= py1:
        return frame
    return frame[py1:py2, px1:px2]


class TableCropClassifierDetector(BaseTableDetector):
    """Fixed-camera table-crop 3-class classifier (occupied / clear / dirty).

    Crops each configured table region at full resolution (e.g. 224x224) so
    small dishes/cups/trays are clearly visible and rare `dirty` states can be
    class-balanced cleanly during training.
    """

    name = "table_crop_cls"

    def __init__(
        self,
        weights: str | Path,
        imgsz: int = 224,
        context_pad: float = 0.15,
        dirty_prob_threshold: float = 0.55,
        min_conf_threshold: float = 0.55,
        device: str | None = None,
        change_scorer: TabletopChangeScorer | None = None,
    ) -> None:
        from ultralytics import YOLO

        self.weights = str(weights)
        self.name = f"crop_cls_{Path(weights).stem}"
        self.model = YOLO(self.weights)
        self.imgsz = imgsz
        self.context_pad = context_pad
        self.dirty_prob_threshold = dirty_prob_threshold
        self.min_conf_threshold = min_conf_threshold
        self.device = device
        self.change_scorer = change_scorer

    def classify_crop(self, crop: np.ndarray) -> tuple[str, float, dict[str, float]]:
        """Return (predicted_label, confidence, probs_by_class) for a single table crop."""
        results = self.model.predict(
            crop, imgsz=self.imgsz, device=self.device, verbose=False
        )
        if not results or results[0].probs is None:
            return "unknown", 0.0, {}
        res = results[0]
        names = res.names or {}
        probs_vec = res.probs.data.cpu().numpy()
        probs_by_class: dict[str, float] = {}
        for idx, p in enumerate(probs_vec):
            raw = str(names.get(idx, idx))
            norm = normalize_table_class_name(raw) or raw
            probs_by_class[norm] = float(p)

        top_label = max(probs_by_class, key=probs_by_class.get)
        top_conf = probs_by_class[top_label]

        # Recall-aware dirty decision: when table is not strongly occupied and
        # dirty probability exceeds threshold, prefer dirty over clear.
        dirty_p = probs_by_class.get("dirty", 0.0)
        occ_p = probs_by_class.get("occupied", 0.0)
        if dirty_p >= self.dirty_prob_threshold and dirty_p >= occ_p * 0.85:
            return "dirty", dirty_p, probs_by_class

        if top_conf < self.min_conf_threshold:
            return "unknown", top_conf, probs_by_class
        return top_label, top_conf, probs_by_class

    def detect_frame(
        self,
        frame: np.ndarray | None,
        ts_ms: int,
        camera_config: CameraConfig,
    ) -> tuple[dict[str, TableObservation], list[Detection]]:
        ok, frame_quality = is_frame_healthy(frame)
        if not ok or frame is None:
            return (
                {
                    t.table_id: TableObservation(
                        ts_ms=ts_ms, frame_ok=False, confidence=0.0, occlusion_ratio=1.0
                    )
                    for t in camera_config.tables
                },
                [],
            )

        observations: dict[str, TableObservation] = {}
        detections: list[Detection] = []
        for table in camera_config.tables:
            all_pts = list(table.table_outline)
            for sz in table.seat_zones:
                all_pts.extend(sz.polygon)
            union_box = polygon_to_bbox(all_pts)
            crop = crop_normalized_box(frame, union_box, context_pad=self.context_pad)
            label, conf, _ = self.classify_crop(crop)

            # Fixed-camera clean-reference change fallback when classifier sees clear
            if (
                label == "clear"
                and self.change_scorer is not None
                and self.change_scorer.has_reference(table.table_id)
            ):
                chg = self.change_scorer.score_frame(table.table_id, frame, table.table_outline)
                if chg.items_detected:
                    label = "dirty"
                    conf = max(conf, min(0.95, chg.score))

            eff_conf = conf * frame_quality

            detections.append(
                Detection(
                    label=label,
                    class_id=-1,
                    confidence=eff_conf,
                    box_norm=union_box,
                )
            )

            if label == "unknown":
                observations[table.table_id] = TableObservation(
                    ts_ms=ts_ms,
                    frame_ok=True,
                    occlusion_ratio=0.0,
                    confidence=min(eff_conf, 0.25),
                    seated_person_present=False,
                    person_in_table_area=False,
                    items_present=False,
                )
            else:
                observations[table.table_id] = TableObservation(
                    ts_ms=ts_ms,
                    frame_ok=True,
                    occlusion_ratio=0.0,
                    confidence=eff_conf,
                    seated_person_present=(label == "occupied"),
                    person_in_table_area=(label == "occupied"),
                    items_present=(label == "dirty"),
                )
        return observations, detections


DEFAULT_DIRTY_ITEM_LABELS: frozenset[str] = frozenset(
    {
        "plate",
        "food tray",
        "cup",
        "glass",
        "bowl",
        "bottle",
        "napkin",
        "leftover food",
    }
)
DEFAULT_PERMANENT_ITEM_LABELS: frozenset[str] = frozenset({"napkin holder"})


class HybridCctvTableDetector(BaseTableDetector):
    """Production local-first CCTV detector for live dirty alerts + batch analytics.

    Stage 1 (every frame, fast): Local YOLO-cls (`table_crop_yolo11s_cls.pt`) decides
      `occupied` vs `empty` (~94% F1). Occupied tables skip Stage 2 for high FPS.
    Stage 2 (ONLY on empty tables): Zooms into the tight tabletop crop and runs:
      - Offline baked open-vocabulary YOLO-World (`yolov8s-worldv2-tableware.pt`)
        to spot plates, trays, cups, glasses, bowls, bottles, leftover food
        (explicitly ignoring permanent `napkin holder` boxes).
      - Optional fixed-camera lighting-invariant `TabletopChangeScorer` when a
        clean tabletop reference is registered.
    """

    name = "hybrid_cctv_live"

    def __init__(
        self,
        occ_cls_weights: str | Path = "weights/table_crop_yolo11s_cls.pt",
        tableware_weights: str | Path = "data/models/yolov8s-worldv2-tableware.pt",
        *,
        change_scorer: TabletopChangeScorer | None = None,
        occ_threshold: float = 0.55,
        dirty_cls_threshold: float = 0.55,
        dish_conf_threshold: float = 0.35,
        min_conf_threshold: float = 0.50,
        occ_context_pad: float = 0.15,
        tabletop_context_pad: float = -0.02,
        tableware_imgsz: int = 320,
        dirty_item_labels: frozenset[str] = DEFAULT_DIRTY_ITEM_LABELS,
        permanent_item_labels: frozenset[str] = DEFAULT_PERMANENT_ITEM_LABELS,
        device: str | None = None,
    ) -> None:
        from ultralytics import YOLO

        self.occ_cls_weights = str(occ_cls_weights)
        self.tableware_weights = str(tableware_weights)
        self.change_scorer = change_scorer
        self.occ_threshold = occ_threshold
        self.dirty_cls_threshold = dirty_cls_threshold
        self.dish_conf_threshold = dish_conf_threshold
        self.min_conf_threshold = min_conf_threshold
        self.occ_context_pad = occ_context_pad
        self.tabletop_context_pad = tabletop_context_pad
        self.tableware_imgsz = tableware_imgsz
        self.dirty_item_labels = {s.lower() for s in dirty_item_labels}
        self.permanent_item_labels = {s.lower() for s in permanent_item_labels}
        self.device = device
        self.name = f"hybrid_{Path(occ_cls_weights).stem}"

        self._occ_cls = TableCropClassifierDetector(
            weights=occ_cls_weights,
            context_pad=occ_context_pad,
            dirty_prob_threshold=dirty_cls_threshold,
            min_conf_threshold=min_conf_threshold,
            device=device,
        )
        self._tableware_model = YOLO(str(tableware_weights))

    def detect_tableware_on_crop(self, tabletop_crop: np.ndarray) -> list[tuple[str, float]]:
        """Run offline baked YOLO-World on an empty tabletop crop and return dirty items."""
        if tabletop_crop is None or tabletop_crop.size == 0:
            return []
        results = self._tableware_model.predict(
            tabletop_crop,
            conf=self.dish_conf_threshold,
            imgsz=self.tableware_imgsz,
            device=self.device,
            verbose=False,
        )
        if not results or results[0].boxes is None:
            return []
        res = results[0]
        names = res.names or {}
        confs = res.boxes.conf.cpu().numpy()
        clss = res.boxes.cls.cpu().numpy().astype(int)
        found: list[tuple[str, float]] = []
        for conf, cls_id in zip(confs, clss):
            lbl = str(names.get(cls_id, cls_id)).strip().lower()
            if lbl in self.permanent_item_labels:
                continue
            if not self.dirty_item_labels or lbl in self.dirty_item_labels:
                found.append((lbl, float(conf)))
        return found

    def classify_table_crops(
        self,
        wide_crop: np.ndarray,
        tabletop_crop: np.ndarray,
        *,
        table_id: str | None = None,
    ) -> tuple[str, float, dict[str, Any]]:
        """Stage 1 fast occupancy -> Stage 2 empty-tabletop cleanliness verifier."""
        cls_label, cls_conf, probs = self._occ_cls.classify_crop(wide_crop)
        p_occ = probs.get("occupied", 0.0)
        p_dirty = probs.get("dirty", 0.0)
        p_clear = probs.get("clear", 0.0)
        details: dict[str, Any] = {
            "p_occ": round(p_occ, 4),
            "p_clear": round(p_clear, 4),
            "p_dirty": round(p_dirty, 4),
        }

        # Stage 1: Occupied -> skip Stage 2 for maximum live speed
        if p_occ >= self.occ_threshold:
            return "occupied", float(p_occ), details

        if max(p_occ, p_clear, p_dirty) < self.min_conf_threshold:
            return "unknown", float(cls_conf), details

        # Stage 2: Empty table -> verify cleanliness with open-vocab tableware + optional clean ref
        items = self.detect_tableware_on_crop(tabletop_crop)
        if items:
            details["detected_items"] = [f"{lbl}:{c:.2f}" for lbl, c in items]
            best_item_conf = max(c for _, c in items)
            return "dirty", float(max(best_item_conf, p_dirty, 0.65)), details

        if (
            self.change_scorer is not None
            and table_id is not None
            and self.change_scorer.has_reference(table_id)
        ):
            chg = self.change_scorer.score_crop(table_id, tabletop_crop)
            details["change_score"] = chg.score
            if chg.items_detected:
                return "dirty", float(max(chg.score, 0.65)), details

        if p_dirty >= self.dirty_cls_threshold:
            return "dirty", float(p_dirty), details

        return "clear", float(max(p_clear, 0.55)), details

    def detect_frame(
        self,
        frame: np.ndarray | None,
        ts_ms: int,
        camera_config: CameraConfig,
    ) -> tuple[dict[str, TableObservation], list[Detection]]:
        ok, frame_quality = is_frame_healthy(frame)
        if not ok or frame is None:
            return (
                {
                    t.table_id: TableObservation(
                        ts_ms=ts_ms, frame_ok=False, confidence=0.0, occlusion_ratio=1.0
                    )
                    for t in camera_config.tables
                },
                [],
            )

        observations: dict[str, TableObservation] = {}
        detections: list[Detection] = []
        for table in camera_config.tables:
            all_pts = list(table.table_outline)
            for sz in table.seat_zones:
                all_pts.extend(sz.polygon)
            union_box = polygon_to_bbox(all_pts)
            table_box = polygon_to_bbox(table.table_outline)

            wide_crop = crop_normalized_box(frame, union_box, context_pad=self.occ_context_pad)
            tabletop_crop = crop_normalized_box(frame, table_box, context_pad=0.04)
            label, conf, _ = self.classify_table_crops(
                wide_crop, tabletop_crop, table_id=table.table_id
            )
            eff_conf = conf * frame_quality

            detections.append(
                Detection(label=label, class_id=-1, confidence=eff_conf, box_norm=union_box)
            )
            if label == "unknown":
                observations[table.table_id] = TableObservation(
                    ts_ms=ts_ms,
                    frame_ok=True,
                    occlusion_ratio=0.0,
                    confidence=min(eff_conf, 0.25),
                    seated_person_present=False,
                    person_in_table_area=False,
                    items_present=False,
                )
            else:
                observations[table.table_id] = TableObservation(
                    ts_ms=ts_ms,
                    frame_ok=True,
                    occlusion_ratio=0.0,
                    confidence=eff_conf,
                    seated_person_present=(label == "occupied"),
                    person_in_table_area=(label == "occupied"),
                    items_present=(label == "dirty"),
                )
        return observations, detections


def _predict_binary_probs(
    model: Any,
    crop: np.ndarray,
    imgsz: int = 224,
    device: str | None = None,
) -> dict[str, float]:
    """Run a YOLO-cls model and return normalized class-name -> probability map."""
    results = model.predict(crop, imgsz=imgsz, device=device, verbose=False)
    if not results or results[0].probs is None:
        return {}
    res = results[0]
    names = res.names or {}
    probs_vec = res.probs.data.cpu().numpy()
    out: dict[str, float] = {}
    for idx, p in enumerate(probs_vec):
        key = str(names.get(idx, idx)).strip().lower().replace("-", "_").replace(" ", "_")
        out[key] = float(p)
    return out


class DecoupledTableClassifierDetector(BaseTableDetector):
    """Two-stage decoupled fixed-camera table classifier.

    Stage 1 (Occupancy Head): `occupied` vs `unoccupied` on the wider table+seat crop.
      Trained with oversampled `dirty` examples inside `unoccupied` so dishes/trays
      cannot be used as a shortcut for `occupied`.
    Stage 2 (Cleanliness Head): `clear` vs `dirty` on the tight tabletop-only crop,
      run ONLY when Stage 1 reports `unoccupied` — eliminating competition with `occupied`.
    Optional fixed-camera `TabletopChangeScorer` boosts dirty recall on eye-level or
      out-of-domain views when a clean tabletop reference is registered.
    """

    name = "decoupled_v3"

    def __init__(
        self,
        occ_weights: str | Path | None = None,
        dirty_weights: str | Path | None = None,
        *,
        occ_predictor: Any = None,
        dirty_predictor: Any = None,
        change_scorer: TabletopChangeScorer | None = None,
        imgsz: int = 224,
        occ_context_pad: float = 0.15,
        dirty_context_pad: float = -0.05,
        occ_threshold: float = 0.55,
        dirty_threshold: float = 0.45,
        min_conf_threshold: float = 0.55,
        device: str | None = None,
    ) -> None:
        self.imgsz = imgsz
        self.occ_context_pad = occ_context_pad
        self.dirty_context_pad = dirty_context_pad
        self.occ_threshold = occ_threshold
        self.dirty_threshold = dirty_threshold
        self.min_conf_threshold = min_conf_threshold
        self.device = device
        self.change_scorer = change_scorer

        if occ_predictor is not None:
            self._occ_fn = occ_predictor
        elif occ_weights is not None:
            from ultralytics import YOLO

            occ_model = YOLO(str(occ_weights))
            self._occ_fn = lambda crop: _predict_binary_probs(
                occ_model, crop, imgsz=self.imgsz, device=self.device
            )
            self.name = f"decoupled_{Path(occ_weights).stem}"
        else:
            raise ValueError("Provide either occ_weights or occ_predictor")

        if dirty_predictor is not None:
            self._dirty_fn = dirty_predictor
        elif dirty_weights is not None:
            from ultralytics import YOLO

            dirty_model = YOLO(str(dirty_weights))
            self._dirty_fn = lambda crop: _predict_binary_probs(
                dirty_model, crop, imgsz=self.imgsz, device=self.device
            )
        else:
            raise ValueError("Provide either dirty_weights or dirty_predictor")

    def classify_table_crops(
        self,
        wide_crop: np.ndarray,
        tight_crop: np.ndarray,
        *,
        table_id: str | None = None,
    ) -> tuple[str, float, dict[str, float]]:
        """Run Stage 1 (occupied vs unoccupied) then Stage 2 (clear vs dirty)."""
        occ_probs = self._occ_fn(wide_crop)
        if not occ_probs:
            return "unknown", 0.0, {}

        p_occ = occ_probs.get("occupied", 0.0)
        p_unocc = occ_probs.get("unoccupied", 1.0 - p_occ)
        occ_conf = max(p_occ, p_unocc)

        if occ_conf < self.min_conf_threshold:
            return "unknown", occ_conf, {"p_occ": p_occ, "p_unocc": p_unocc}

        if p_occ >= self.occ_threshold:
            return "occupied", p_occ, {"p_occ": p_occ, "p_unocc": p_unocc}

        # Stage 2: Unoccupied -> classify tight tabletop surface as clear vs dirty
        dirty_probs = self._dirty_fn(tight_crop)
        if not dirty_probs:
            return "unknown", 0.0, {"p_occ": p_occ, "p_unocc": p_unocc}

        p_dirty = dirty_probs.get("dirty", 0.0)
        p_clear = dirty_probs.get("clear", 1.0 - p_dirty)
        clean_conf = max(p_dirty, p_clear)

        details = {
            "p_occ": p_occ,
            "p_unocc": p_unocc,
            "p_dirty": p_dirty,
            "p_clear": p_clear,
        }

        # Optional fixed-camera clean-reference change signal
        if (
            self.change_scorer is not None
            and table_id is not None
            and self.change_scorer.has_reference(table_id)
        ):
            change = self.change_scorer.score_crop(table_id, tight_crop)
            details["change_score"] = change.score
            # Strong structural tabletop change overrides borderline clear predictions
            if change.items_detected and p_dirty >= 0.20:
                eff_dirty = max(p_dirty, change.score)
                return "dirty", float(eff_dirty), details

        if p_dirty >= self.dirty_threshold:
            return "dirty", p_dirty, details

        if clean_conf < self.min_conf_threshold:
            return "unknown", clean_conf, details

        return "clear", p_clear, details

    def detect_frame(
        self,
        frame: np.ndarray | None,
        ts_ms: int,
        camera_config: CameraConfig,
    ) -> tuple[dict[str, TableObservation], list[Detection]]:
        ok, frame_quality = is_frame_healthy(frame)
        if not ok or frame is None:
            return (
                {
                    t.table_id: TableObservation(
                        ts_ms=ts_ms, frame_ok=False, confidence=0.0, occlusion_ratio=1.0
                    )
                    for t in camera_config.tables
                },
                [],
            )

        observations: dict[str, TableObservation] = {}
        detections: list[Detection] = []
        for table in camera_config.tables:
            all_pts = list(table.table_outline)
            for sz in table.seat_zones:
                all_pts.extend(sz.polygon)
            union_box = polygon_to_bbox(all_pts)
            table_box = polygon_to_bbox(table.table_outline)

            wide_crop = crop_normalized_box(frame, union_box, context_pad=self.occ_context_pad)
            tight_crop = crop_normalized_box(frame, table_box, context_pad=0.02)
            label, conf, _ = self.classify_table_crops(
                wide_crop, tight_crop, table_id=table.table_id
            )
            eff_conf = conf * frame_quality

            detections.append(
                Detection(label=label, class_id=-1, confidence=eff_conf, box_norm=union_box)
            )
            if label == "unknown":
                observations[table.table_id] = TableObservation(
                    ts_ms=ts_ms,
                    frame_ok=True,
                    occlusion_ratio=0.0,
                    confidence=min(eff_conf, 0.25),
                    seated_person_present=False,
                    person_in_table_area=False,
                    items_present=False,
                )
            else:
                observations[table.table_id] = TableObservation(
                    ts_ms=ts_ms,
                    frame_ok=True,
                    occlusion_ratio=0.0,
                    confidence=eff_conf,
                    seated_person_present=(label == "occupied"),
                    person_in_table_area=(label == "occupied"),
                    items_present=(label == "dirty"),
                )
        return observations, detections


_TABLEWARE_BACKENDS = frozenset({"cctv_live", "hybrid_cctv"})


def describe_detector_stages(
    backend: str,
    detector: BaseTableDetector,
    *,
    tableware_weights: str | Path | None,
) -> dict[str, Any]:
    """Report which detection stages a run actually uses.

    `cctv_live` and `hybrid_cctv` include the offline YOLO-World tableware model, but both
    still run when its weights file is missing: `cctv_live` drops the stage and
    `hybrid_cctv` falls back to the crop classifier. The report says so, with one warning
    per missing stage, so such a run never passes for the full detector.
    """
    part_of_backend = backend in _TABLEWARE_BACKENDS
    loaded = getattr(detector, "_tableware_model", None) is not None
    warnings: list[str] = []
    if part_of_backend and not loaded:
        if backend == "cctv_live":
            warnings.append(
                f"backend cctv_live is running WITHOUT its YOLO-World tableware stage: "
                f"{tableware_weights} was not found. Item evidence comes only from the "
                "clean-reference change and COCO dish classes."
            )
        else:
            warnings.append(
                f"backend hybrid_cctv fell back to {detector.name}: the YOLO-World tableware "
                f"weights {tableware_weights} were not found, so the hybrid detector is not running."
            )
    return {
        "backend": backend,
        "detector": detector.name,
        "tableware_model": {
            "part_of_backend": part_of_backend,
            "loaded": loaded,
            "path": str(tableware_weights) if part_of_backend and tableware_weights is not None else None,
        },
        "warnings": warnings,
    }
