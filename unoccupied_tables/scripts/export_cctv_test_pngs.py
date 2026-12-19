"""Export annotated unseen overhead CCTV test PNGs for manual visual verification.

Renders predictions from a trained table-crop classifier (default: v4) on diverse
frames from the frozen, unseen-camera test split (`cam2_1hour` and `place_a_sample`),
plus a multi-frame seating utilization & location-issue heatmap on `cam2_1hour`.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import cv2
import numpy as np

from delever_vision.analytics import (
    AnalyticsConfig,
    compute_table_analytics,
    render_seating_heatmap_png,
    write_analytics_report,
)
from delever_vision.config import CameraConfig, Resolution, StateMachineConfig, TableConfig
from delever_vision.dataset_prep import UNIFIED_CLASSES
from delever_vision.detector import TableCropClassifierDetector, crop_normalized_box
from delever_vision.evaluate import _yolo_box_to_xyxy
from delever_vision.geometry import bbox_iou
from delever_vision.state_machine import TableObservation, TableStateMachine


COLORS = {
    "clear": (70, 210, 70),
    "occupied": (235, 145, 45),
    "dirty": (45, 45, 240),
    "unknown": (150, 150, 150),
}


def render_annotated_cctv(
    img_path: Path,
    lbl_path: Path,
    det: TableCropClassifierDetector,
    title: str,
    out_png: Path,
) -> dict:
    frame = cv2.imread(str(img_path))
    assert frame is not None
    h, w = frame.shape[:2]
    scale = 960.0 / max(h, w)
    canvas = cv2.resize(frame, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_CUBIC)
    ch, cw = canvas.shape[:2]
    overlay = canvas.copy()

    correct = 0
    total = 0
    details = []
    for idx, line in enumerate(lbl_path.read_text(encoding="utf-8").splitlines(), start=1):
        p = line.strip().split()
        if len(p) < 5:
            continue
        gt = UNIFIED_CLASSES[int(p[0])]
        box = _yolo_box_to_xyxy(*map(float, p[1:5]))
        pred, conf, _ = det.classify_crop(crop_normalized_box(frame, box, context_pad=0.15))
        ok = pred == gt
        total += 1
        if ok:
            correct += 1
        details.append({"table": f"T{idx:02d}", "gt": gt, "pred": pred, "conf": round(conf, 2), "ok": ok})

        x1, y1, x2, y2 = int(box[0] * cw), int(box[1] * ch), int(box[2] * cw), int(box[3] * ch)
        col = COLORS.get(pred, (200, 200, 200))
        cv2.rectangle(overlay, (x1, y1), (x2, y2), col, -1)
        cv2.rectangle(canvas, (x1, y1), (x2, y2), col, 3)

        tag = f"T{idx:02d} {pred.upper()} ({conf:.2f})"
        gt_tag = "OK" if ok else f"MISS (true:{gt})"
        gt_col = (120, 255, 120) if ok else (0, 255, 255)
        cv2.putText(canvas, tag, (x1 + 4, max(48, y1 + 22)), cv2.FONT_HERSHEY_SIMPLEX, 0.52, (0, 0, 0), 3)
        cv2.putText(canvas, tag, (x1 + 4, max(48, y1 + 22)), cv2.FONT_HERSHEY_SIMPLEX, 0.52, (255, 255, 255), 2)
        cv2.putText(canvas, gt_tag, (x1 + 4, max(68, y1 + 42)), cv2.FONT_HERSHEY_SIMPLEX, 0.46, (0, 0, 0), 3)
        cv2.putText(canvas, gt_tag, (x1 + 4, max(68, y1 + 42)), cv2.FONT_HERSHEY_SIMPLEX, 0.46, gt_col, 2)

    cv2.addWeighted(overlay, 0.22, canvas, 0.78, 0, canvas)
    cv2.rectangle(canvas, (0, 0), (cw, 36), (18, 18, 18), -1)
    hud = f"{title} | Score: {correct}/{total} | Green=CLEAR  Orange=OCCUPIED  Red=DIRTY"
    cv2.putText(canvas, hud, (10, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.50, (255, 255, 255), 1)
    cv2.imwrite(str(out_png), canvas)
    return {"file": out_png.name, "correct": correct, "total": total, "tables": details}


def build_cam2_sequence_heatmap(
    prep: Path,
    cam2_entries: list[dict],
    det: TableCropClassifierDetector,
    out_dir: Path,
) -> dict:
    """Cluster fixed table positions across all cam2_1hour test frames and render a realistic CCTV heatmap."""
    # Discover fixed table boxes in cam2_1hour by IoU clustering ground-truth table positions
    clusters: list[list[tuple[float, float, float, float]]] = []
    for e in cam2_entries:
        for line in (prep / e["label"]).read_text(encoding="utf-8").splitlines():
            p = line.strip().split()
            if len(p) < 5:
                continue
            box = _yolo_box_to_xyxy(*map(float, p[1:5]))
            placed = False
            for cl in clusters:
                rep = tuple(float(np.mean([b[k] for b in cl])) for k in range(4))
                if bbox_iou(box, rep) >= 0.45:
                    cl.append(box)
                    placed = True
                    break
            if not placed:
                clusters.append([box])

    # Keep tables seen in at least 30% of cam2 frames
    fixed_boxes = []
    for cl in clusters:
        if len(cl) >= max(5, int(0.30 * len(cam2_entries))):
            fixed_boxes.append(tuple(float(np.mean([b[k] for b in cl])) for k in range(4)))
    fixed_boxes.sort(key=lambda b: (round(b[1], 1), b[0]))

    tables = []
    for i, (x1, y1, x2, y2) in enumerate(fixed_boxes, start=1):
        tables.append(
            TableConfig(
                table_id=f"T{i:02d}",
                zone="cam2_hall",
                seat_count=4,
                table_outline=[[x1, y1], [x2, y1], [x2, y2], [x1, y2]],
                seat_zones=[],
            )
        )

    cam_cfg = CameraConfig(
        camera_id="cctv_cam2_1hour",
        clip_id="frozen_test_cam2_1hour",
        resolution=Resolution(width=960, height=960),
        tables=tables,
        thresholds=StateMachineConfig(
            occupied_enter_ms=10000,
            absence_grace_ms=20000,
            clear_confirm_ms=5000,
            vote_window_size=3,
            items_enter_votes=2,
            items_exit_votes=0,
            seated_enter_votes=2,
            seated_exit_votes=0,
            max_frame_gap_ms=40000,
        ),
    )

    # Replay all 103 cam2 frames at 30s simulated intervals (~51 min shift)
    machines = {
        t.table_id: TableStateMachine("cctv_cam2_test", cam_cfg.camera_id, t.table_id, config=cam_cfg.thresholds)
        for t in tables
    }
    all_events = []
    bg_frame = None
    step_ms = 30_000
    for idx, e in enumerate(cam2_entries):
        ts_ms = idx * step_ms
        frame = cv2.imread(str(prep / e["image"]))
        if frame is None:
            continue
        if bg_frame is None:
            bg_frame = cv2.resize(frame, (960, 960), interpolation=cv2.INTER_CUBIC)
        for tcfg, box in zip(tables, fixed_boxes):
            pred, conf, _ = det.classify_crop(crop_normalized_box(frame, box, context_pad=0.15))
            obs = TableObservation(
                ts_ms=ts_ms,
                frame_ok=True,
                confidence=conf if pred != "unknown" else 0.2,
                seated_person_present=(pred == "occupied"),
                person_in_table_area=(pred == "occupied"),
                items_present=(pred == "dirty"),
            )
            all_events.extend(machines[tcfg.table_id].update(obs))

    end_ms = len(cam2_entries) * step_ms
    report = compute_table_analytics(
        cam_cfg,
        all_events,
        window_start_ms=0,
        window_end_ms=end_ms,
        analytics_config=AnalyticsConfig(min_seating_visit_ms=60_000, min_choice_opportunities=6),
        run_id="cctv_cam2_test",
    )
    write_analytics_report(report, out_dir / "cctv_cam2_analytics.json")
    render_seating_heatmap_png(report, out_dir / "cctv_cam2_heatmap.png", background_frame=bg_frame)
    return {
        "tables_discovered": len(tables),
        "frames_replayed": len(cam2_entries),
        "flagged_for_location_inspection": report.flagged_for_location_inspection,
        "observing_for_location_issues": report.observing_for_location_issues,
        "per_table": [
            {
                "table_id": t.table_id,
                "occ_pct": round(t.occupancy_utilization * 100, 1),
                "clean_pct": round(t.available_idle_share * 100, 1),
                "dirty_pct": round(t.uncleared_share * 100, 1),
                "status": t.location_observation_status,
            }
            for t in report.tables
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Export annotated unseen overhead CCTV test PNGs.")
    parser.add_argument("--weights", type=Path, default=Path("weights/table_crop_yolo11s_cls_v4.pt"))
    parser.add_argument("--out-dir", type=Path, default=Path("data/demo_verify/cctv_tests"))
    args = parser.parse_args()

    det = TableCropClassifierDetector(args.weights, dirty_prob_threshold=0.35, min_conf_threshold=0.55)
    prep = Path("data/prepared")
    manifest = json.loads((prep / "frozen_test_manifest.json").read_text(encoding="utf-8"))
    args.out_dir.mkdir(parents=True, exist_ok=True)

    ct_dirty, ct_mixed, foh_list, cam2_all = [], [], [], []
    for e in manifest["entries"]:
        lbl_p = prep / e["label"]
        clss = {int(l.split()[0]) for l in lbl_p.read_text(encoding="utf-8").splitlines() if l.strip()}
        if e["dataset"] == "clean_table_v4":
            cam2_all.append(e)
            if 2 in clss:
                ct_dirty.append(e)
            elif 0 in clss and 1 in clss:
                ct_mixed.append(e)
        else:
            foh_list.append(e)

    picked = []
    for lst, k, prefix in [
        (ct_dirty, 4, "cctv_cam2_dirty"),
        (ct_mixed, 3, "cctv_cam2_mixed"),
        (foh_list, 3, "cctv_foh_placeA"),
    ]:
        step = max(1, len(lst) // k)
        for i, e in enumerate(lst[::step][:k], start=1):
            picked.append((f"{prefix}_{i:02d}", e))

    summary = []
    for name, e in picked:
        res = render_annotated_cctv(
            prep / e["image"],
            prep / e["label"],
            det,
            f"Unseen CCTV ({name}) [{args.weights.stem}]",
            args.out_dir / f"{name}.png",
        )
        summary.append(res)

    cam2_summary = build_cam2_sequence_heatmap(prep, cam2_all, det, args.out_dir)
    out_meta = {"annotated_frames": summary, "cam2_sequence_heatmap": cam2_summary}
    (args.out_dir / "summary.json").write_text(json.dumps(out_meta, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(out_meta, indent=2))


if __name__ == "__main__":
    main()
