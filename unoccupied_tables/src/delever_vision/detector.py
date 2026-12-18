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
    ) -> None:
        from ultralytics import YOLO

        self.weights = weights
        self.name = f"coco_{Path(weights).stem}"
        self.model = YOLO(weights)
        self.person_conf = person_conf
        self.dish_conf = dish_conf
        self.imgsz = imgsz
        self.device = device
        self._target_classes = sorted({COCO_PERSON_CLASS, *COCO_DISH_CLASSES})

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
                table, ts_ms, people, dishes, frame_quality
            )
        return observations, detections

    def _observe_table(
        self,
        table: TableConfig,
        ts_ms: int,
        people: list[Detection],
        dishes: list[Detection],
        frame_quality: float,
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

            # Check seat zones for seated guests
            in_seat = False
            if table.seat_zones:
                for sz in table.seat_zones:
                    if point_in_polygon(anchor_x, anchor_y, sz.polygon):
                        in_seat = True
                        break
                    frac_box, frac_seat = box_overlap_with_polygon_ratio(
                        p.box_norm, sz.polygon
                    )
                    if frac_box >= 0.25 or frac_seat >= 0.30:
                        in_seat = True
                        break
            else:
                # Fallback if no seat zones configured: check expanded tabletop area
                if bbox_iou(p.box_norm, expanded_table_box) >= 0.15:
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
        items_present = len(dish_confs) > 0

        if seated_present:
            # A seated guest leaning slightly over their own table is normal, not camera occlusion
            effective_occlusion = min(max_tabletop_occlusion, 0.30)
            conf = float(np.mean(seated_confs)) * frame_quality
        elif items_present:
            effective_occlusion = max_tabletop_occlusion
            conf = float(np.mean(dish_confs)) * frame_quality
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
            table_box = polygon_to_bbox(table.table_outline)
            best_det: Detection | None = None
            best_score = 0.0
            for d in detections:
                if d.label not in {"occupied", "clear", "dirty"}:
                    continue
                iou = bbox_iou(d.box_norm, table_box)
                if iou > best_score:
                    best_score = iou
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
