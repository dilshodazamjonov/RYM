"""Automatic clean-tabletop reference extraction from 12 AM / quiet recordings.

Builds a clean, person-free reference crop for each configured table from:
1. A dedicated clean reference image (`reference_frame`), OR
2. A quiet/earliest 12 AM camera recording (`reference_video`), OR
3. The input video itself (`auto_reference=True`), scanning frames and selecting
   per-table moments with zero/fewest people and highest clean probability, then
   computing a pixel-wise temporal median across the top-K cleanest frames so
   transient passersby or compression noise are erased automatically.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from delever_vision.config import CameraConfig, TableConfig
from delever_vision.detector import (
    COCO_DISH_CLASSES,
    COCO_PERSON_CLASS,
    CocoYoloTableDetector,
    TableCropClassifierDetector,
    crop_normalized_box,
    is_frame_healthy,
)
from delever_vision.geometry import (
    bbox_iou,
    box_overlap_with_polygon_ratio,
    crop_tabletop,
    point_in_polygon,
    polygon_to_bbox,
)
from delever_vision.tabletop_change import TabletopChangeScorer, _crop_mask_for_polygon


@dataclass
class TableReferenceInfo:
    table_id: str
    status: str  # "registered" | "no_empty_frame_found"
    source_mode: str  # "reference_frame" | "reference_video" | "auto_from_video"
    frames_used: int
    sample_timestamps_ms: list[int]
    min_room_people: int
    best_clear_prob: float | None = None
    saved_crop_path: str | None = None


@dataclass
class ReferenceBuildResult:
    scorer: TabletopChangeScorer
    source_mode: str
    source_path: str
    quietest_frame_ts_ms: int | None
    quietest_frame_people_count: int | None
    quietest_frame_path: str | None
    tables: list[TableReferenceInfo]


def _person_overlaps_table(
    person_box: tuple[float, float, float, float],
    table: TableConfig,
) -> bool:
    px1, py1, px2, py2 = person_box
    anchor_x = 0.5 * (px1 + px2)
    anchor_y = py1 + 0.70 * (py2 - py1)
    _, tabletop_cov = box_overlap_with_polygon_ratio(person_box, table.table_outline)
    if tabletop_cov >= 0.08:
        return True
    for sz in table.seat_zones:
        sz_y2 = polygon_to_bbox(sz.polygon)[3]
        if py2 > sz_y2 + 0.10:
            continue
        if point_in_polygon(anchor_x, anchor_y, sz.polygon):
            return True
        frac_box, frac_seat = box_overlap_with_polygon_ratio(person_box, sz.polygon)
        if frac_box >= 0.35 or (frac_box >= 0.22 and frac_seat >= 0.40):
            return True
    table_box = polygon_to_bbox(table.table_outline)
    expanded = (
        max(0.0, table_box[0] - 0.05),
        max(0.0, table_box[1] - 0.05),
        min(1.0, table_box[2] + 0.05),
        min(1.0, table_box[3] + 0.05),
    )
    return bbox_iou(person_box, expanded) >= 0.10


def build_reference_from_image(
    camera_config: CameraConfig,
    image_path: str | Path,
    *,
    change_threshold: float = 0.28,
    save_dir: str | Path | None = None,
) -> ReferenceBuildResult:
    """Register every non-excluded table from a single clean snapshot (e.g. 12 AM photo)."""
    img_p = Path(image_path)
    frame = cv2.imread(str(img_p))
    if frame is None:
        raise FileNotFoundError(f"Could not read reference image: {img_p}")

    scorer = TabletopChangeScorer(change_threshold=change_threshold)
    out_dir = Path(save_dir) if save_dir else None
    if out_dir is not None:
        out_dir.mkdir(parents=True, exist_ok=True)

    table_infos: list[TableReferenceInfo] = []
    for t in camera_config.tables:
        if t.excluded:
            continue
        scorer.register_reference_frame(t.table_id, frame, t.table_outline)
        saved_crop: str | None = None
        if out_dir is not None:
            crop = crop_tabletop(frame, t.table_outline, padding=0.04)
            crop_p = out_dir / f"ref_{camera_config.camera_id}_{t.table_id}.jpg"
            cv2.imwrite(str(crop_p), crop)
            saved_crop = str(crop_p.as_posix())
        table_infos.append(
            TableReferenceInfo(
                table_id=t.table_id,
                status="registered",
                source_mode="reference_frame",
                frames_used=1,
                sample_timestamps_ms=[0],
                min_room_people=0,
                saved_crop_path=saved_crop,
            )
        )

    res = ReferenceBuildResult(
        scorer=scorer,
        source_mode="reference_frame",
        source_path=str(img_p.as_posix()),
        quietest_frame_ts_ms=0,
        quietest_frame_people_count=0,
        quietest_frame_path=str(img_p.as_posix()),
        tables=table_infos,
    )
    _save_reference_manifest(res, out_dir)
    return res


def build_reference_from_video(
    camera_config: CameraConfig,
    video_path: str | Path,
    *,
    source_mode: str = "reference_video",
    person_detector: CocoYoloTableDetector | None = None,
    cls_detector: TableCropClassifierDetector | None = None,
    max_samples: int = 36,
    top_k_median: int = 5,
    change_threshold: float = 0.28,
    min_auto_clear_prob: float = 0.45,
    save_dir: str | Path | None = None,
) -> ReferenceBuildResult:
    """Scan a 12 AM / quiet (or live) video and build a temporal-median clean reference per table.

    - Prefers frames with 0 people overlapping the table and fewest total people in the room.
    - When `cls_detector` is supplied, also prefers frames with highest `p_clear` and rejects
      frames where the table looks occupied (`p_occupied >= 0.60`).
    - In `auto_from_video` mode (scanning an active shift clip rather than a guaranteed-clean
      12 AM recording), also rejects frames where `p_clear < min_auto_clear_prob` so a table
      that was only ever seen with leftover dishes is never poisoned as a "clean" reference.
    - If a table is never cleanly empty in the scanned frames, skips registering a false reference.
    """
    vid_p = Path(video_path)
    cap = cv2.VideoCapture(str(vid_p))
    if not cap.isOpened():
        raise FileNotFoundError(f"Could not open video for clean reference extraction: {vid_p}")

    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    native_fps = float(cap.get(cv2.CAP_PROP_FPS) or camera_config.fps_hint or 30.0)
    if native_fps <= 0:
        native_fps = 30.0

    # Sample evenly across the video (or every ~1s for short clips)
    if total_frames > 0:
        sample_indices = sorted(
            set(np.linspace(0, max(0, total_frames - 1), num=min(max_samples, total_frames), dtype=int).tolist())
        )
    else:
        sample_indices = list(range(0, max_samples * int(native_fps), max(1, int(native_fps))))

    active_tables = [t for t in camera_config.tables if not t.excluded]
    # Per-table list of (score, ts_ms, room_people, p_clear, crop_bgr, frame_shape)
    candidates: dict[str, list[tuple[float, int, int, float | None, np.ndarray, tuple[int, int]]]] = {
        t.table_id: [] for t in active_tables
    }

    quietest_frame: tuple[int, int, np.ndarray] | None = None  # (people_count, ts_ms, frame)

    try:
        for fidx in sample_indices:
            cap.set(cv2.CAP_PROP_POS_FRAMES, int(fidx))
            ok, frame = cap.read()
            if not ok or frame is None:
                continue
            healthy, _ = is_frame_healthy(frame)
            if not healthy:
                continue
            pos_ms = cap.get(cv2.CAP_PROP_POS_MSEC)
            ts_ms = int(round(pos_ms)) if pos_ms and pos_ms > 0 else int(round((fidx / native_fps) * 1000.0))

            people_boxes: list[tuple[float, float, float, float]] = []
            dish_boxes: list[tuple[float, float, float, float]] = []
            if person_detector is not None:
                raw_dets = person_detector.run_raw_detections(frame)
                people_boxes = [d.box_norm for d in raw_dets if d.class_id == COCO_PERSON_CLASS]
                dish_boxes = [d.box_norm for d in raw_dets if d.class_id in COCO_DISH_CLASSES]

            room_people = len(people_boxes)
            if quietest_frame is None or room_people < quietest_frame[0]:
                quietest_frame = (room_people, ts_ms, frame.copy())

            h, w = frame.shape[:2]
            for t in active_tables:
                table_has_person = any(_person_overlaps_table(pb, t) for pb in people_boxes)
                if table_has_person:
                    continue

                if source_mode == "auto_from_video" and dish_boxes:
                    table_has_dish = any(
                        point_in_polygon(
                            0.5 * (db[0] + db[2]), 0.5 * (db[1] + db[3]), t.table_outline
                        )
                        or box_overlap_with_polygon_ratio(db, t.table_outline)[0] >= 0.35
                        for db in dish_boxes
                    )
                    if table_has_dish:
                        continue

                p_clear: float | None = None
                if cls_detector is not None:
                    all_pts = list(t.table_outline)
                    for sz in t.seat_zones:
                        all_pts.extend(sz.polygon)
                    union_box = polygon_to_bbox(all_pts)
                    wide = crop_normalized_box(frame, union_box, context_pad=cls_detector.context_pad)
                    _, _, probs = cls_detector.classify_crop(wide)
                    if probs.get("occupied", 0.0) >= 0.60:
                        continue
                    p_clear = float(probs.get("clear", 0.0))
                    if source_mode == "auto_from_video" and p_clear < min_auto_clear_prob:
                        continue

                crop = crop_tabletop(frame, t.table_outline, padding=0.04)
                if crop.size == 0:
                    continue

                # Higher score = cleaner & quieter (prefer p_clear high, room_people low, earlier timestamp slightly)
                clear_bonus = (p_clear * 10.0) if p_clear is not None else 0.0
                score = clear_bonus - (room_people * 0.5) - (ts_ms / 1e8)
                candidates[t.table_id].append((score, ts_ms, room_people, p_clear, crop, (h, w)))
    finally:
        cap.release()

    scorer = TabletopChangeScorer(change_threshold=change_threshold)
    out_dir = Path(save_dir) if save_dir else None
    if out_dir is not None:
        out_dir.mkdir(parents=True, exist_ok=True)

    quietest_path: str | None = None
    if quietest_frame is not None and out_dir is not None:
        qf_path = out_dir / f"quietest_room_{camera_config.camera_id}.jpg"
        cv2.imwrite(str(qf_path), quietest_frame[2])
        quietest_path = str(qf_path.as_posix())

    table_infos: list[TableReferenceInfo] = []
    for t in active_tables:
        cands = sorted(candidates[t.table_id], key=lambda item: -item[0])[:top_k_median]
        if not cands:
            table_infos.append(
                TableReferenceInfo(
                    table_id=t.table_id,
                    status="no_empty_frame_found",
                    source_mode=source_mode,
                    frames_used=0,
                    sample_timestamps_ms=[],
                    min_room_people=quietest_frame[0] if quietest_frame else 0,
                )
            )
            continue

        # Build pixel-wise temporal median across the top-K cleanest crops
        target_h, target_w = cands[0][4].shape[:2]
        stack = np.stack(
            [cv2.resize(c[4], (target_w, target_h), interpolation=cv2.INTER_AREA) for c in cands],
            axis=0,
        )
        median_crop = np.median(stack, axis=0).astype(np.uint8)
        frame_shape = cands[0][5]
        mask = _crop_mask_for_polygon(frame_shape, t.table_outline, size=scorer.size)
        scorer.register_reference_crop(t.table_id, median_crop, mask=mask)

        saved_crop: str | None = None
        if out_dir is not None:
            crop_p = out_dir / f"ref_{camera_config.camera_id}_{t.table_id}.jpg"
            cv2.imwrite(str(crop_p), median_crop)
            saved_crop = str(crop_p.as_posix())

        clear_vals = [c[3] for c in cands if c[3] is not None]
        table_infos.append(
            TableReferenceInfo(
                table_id=t.table_id,
                status="registered",
                source_mode=source_mode,
                frames_used=len(cands),
                sample_timestamps_ms=[c[1] for c in cands],
                min_room_people=min(c[2] for c in cands),
                best_clear_prob=round(max(clear_vals), 4) if clear_vals else None,
                saved_crop_path=saved_crop,
            )
        )

    res = ReferenceBuildResult(
        scorer=scorer,
        source_mode=source_mode,
        source_path=str(vid_p.as_posix()),
        quietest_frame_ts_ms=quietest_frame[1] if quietest_frame else None,
        quietest_frame_people_count=quietest_frame[0] if quietest_frame else None,
        quietest_frame_path=quietest_path,
        tables=table_infos,
    )
    _save_reference_manifest(res, out_dir)
    return res


def _save_reference_manifest(res: ReferenceBuildResult, out_dir: Path | None) -> None:
    if out_dir is None:
        return
    payload: dict[str, Any] = {
        "source_mode": res.source_mode,
        "source_path": res.source_path,
        "quietest_frame_ts_ms": res.quietest_frame_ts_ms,
        "quietest_frame_people_count": res.quietest_frame_people_count,
        "quietest_frame_path": res.quietest_frame_path,
        "tables": [asdict(t) for t in res.tables],
    }
    (out_dir / "reference_manifest.json").write_text(
        json.dumps(payload, indent=2) + "\n", encoding="utf-8"
    )
