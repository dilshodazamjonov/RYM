"""CLI to run the table monitoring pipeline on a video clip and emit JSONL events."""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict
from pathlib import Path

import cv2
from dotenv import load_dotenv

from delever_vision.analytics import (
    AnalyticsConfig,
    compute_table_analytics,
    render_seating_heatmap_png,
    write_analytics_report,
)
from delever_vision.config import CameraConfig
from delever_vision.detector import (
    CleanTableModelDetector,
    CocoYoloTableDetector,
    DecoupledTableClassifierDetector,
    HybridCctvTableDetector,
    TableCropClassifierDetector,
)
from delever_vision.pipeline import run_video_pipeline
from delever_vision.tabletop_change import TabletopChangeScorer


def _build_reference_scorer(
    cam_cfg: CameraConfig,
    video_path: Path,
    reference_frame: Path | None,
    reference_ts_ms: int | None,
    change_threshold: float,
) -> TabletopChangeScorer | None:
    if reference_frame is None and reference_ts_ms is None:
        return None
    ref_img = None
    if reference_frame is not None:
        ref_img = cv2.imread(str(reference_frame))
        if ref_img is None:
            raise FileNotFoundError(f"Could not read reference frame image: {reference_frame}")
    elif reference_ts_ms is not None:
        cap = cv2.VideoCapture(str(video_path))
        if not cap.isOpened():
            raise FileNotFoundError(f"Could not open video for reference frame: {video_path}")
        try:
            cap.set(cv2.CAP_PROP_POS_MSEC, float(reference_ts_ms))
            ok, frame = cap.read()
            if not ok or frame is None:
                raise RuntimeError(f"Failed to read frame at {reference_ts_ms} ms from {video_path}")
            ref_img = frame
        finally:
            cap.release()

    scorer = TabletopChangeScorer(change_threshold=change_threshold)
    for t in cam_cfg.tables:
        if not t.excluded:
            scorer.register_reference_frame(t.table_id, ref_img, t.table_outline)
    return scorer


def main() -> None:
    load_dotenv()
    parser = argparse.ArgumentParser(description="Run table monitoring pipeline on a clip.")
    parser.add_argument("--config", type=Path, required=True, help="Path to camera config JSON")
    parser.add_argument("--video", type=Path, default=None, help="Override video_path from config")
    parser.add_argument("--run-id", type=str, default="demo1", help="Deterministic run_id")
    parser.add_argument(
        "--backend",
        choices=["hybrid_cctv", "crop_cls", "coco", "clean_table", "decoupled"],
        default="hybrid_cctv",
        help="Detector backend (default: hybrid_cctv for live dirty alerts + batch analytics)",
    )
    parser.add_argument(
        "--weights",
        type=str,
        default=None,
        help="Primary YOLO weights path (occupancy cls for hybrid_cctv/crop_cls)",
    )
    parser.add_argument(
        "--tableware-weights",
        type=str,
        default="data/models/yolov8s-worldv2-tableware.pt",
        help="Baked offline YOLO-World tableware weights for --backend hybrid_cctv",
    )
    parser.add_argument(
        "--dirty-weights",
        type=str,
        default=None,
        help="Stage-2 cleanliness weights when --backend decoupled",
    )
    parser.add_argument(
        "--reference-frame",
        type=Path,
        default=None,
        help="Optional clean-room reference image for lighting-invariant tabletop change detection",
    )
    parser.add_argument(
        "--reference-ts-ms",
        type=int,
        default=None,
        help="Optional timestamp (ms) in the input video where tables are clean to extract reference",
    )
    parser.add_argument(
        "--change-threshold",
        type=float,
        default=0.28,
        help="TabletopChangeScorer threshold (0..1) when reference frame is supplied",
    )
    parser.add_argument("--out-events", type=Path, required=True, help="Output JSONL path")
    parser.add_argument(
        "--out-video",
        type=Path,
        default=None,
        help="Optional path to save annotated MP4 replay clip with live table overlays",
    )
    parser.add_argument(
        "--out-analytics",
        type=Path,
        default=None,
        help="Optional path to write per-table utilization & location-issue analytics JSON",
    )
    parser.add_argument(
        "--out-heatmap",
        type=Path,
        default=None,
        help="Optional path to render seating utilization heatmap PNG",
    )
    parser.add_argument(
        "--min-choice-opportunities",
        type=int,
        default=10,
        help="Comparable choice opportunities needed to confirm a location inspection flag",
    )
    parser.add_argument("--snapshots-dir", type=Path, default=None, help="Optional snapshot dir")
    parser.add_argument("--max-seconds", type=float, default=None, help="Optional clip duration cap")
    args = parser.parse_args()

    cam_cfg = CameraConfig.from_json_file(args.config)
    video_path = args.video or Path(cam_cfg.video_path)
    change_scorer = _build_reference_scorer(
        cam_cfg, video_path, args.reference_frame, args.reference_ts_ms, args.change_threshold
    )

    if args.backend == "hybrid_cctv":
        occ_weights = args.weights or "weights/table_crop_yolo11s_cls.pt"
        tw_path = Path(args.tableware_weights)
        if tw_path.exists():
            detector = HybridCctvTableDetector(
                occ_cls_weights=occ_weights,
                tableware_weights=tw_path,
                change_scorer=change_scorer,
            )
        else:
            print(
                f"[WARN] {tw_path} not found locally; falling back to crop_cls ({occ_weights})."
            )
            detector = TableCropClassifierDetector(
                weights=occ_weights, change_scorer=change_scorer
            )
    elif args.backend == "coco":
        coco_weights = args.weights or "data/models/yolo11n.pt"
        detector = CocoYoloTableDetector(weights=coco_weights, change_scorer=change_scorer)
    elif args.backend == "crop_cls":
        cls_weights = args.weights or "weights/table_crop_yolo11s_cls.pt"
        detector = TableCropClassifierDetector(weights=cls_weights, change_scorer=change_scorer)
    elif args.backend == "decoupled":
        occ_weights = args.weights or "weights/head1_occ_vs_unocc.pt"
        dirty_weights = args.dirty_weights or "weights/head2_clear_vs_dirty.pt"
        detector = DecoupledTableClassifierDetector(
            occ_weights=occ_weights,
            dirty_weights=dirty_weights,
            change_scorer=change_scorer,
        )
    else:
        table_weights = args.weights or "weights/table_state_yolo11n.pt"
        detector = CleanTableModelDetector(
            weights=table_weights if Path(table_weights).exists() else None
        )

    events, stats = run_video_pipeline(
        video_path=video_path,
        camera_config=cam_cfg,
        detector=detector,
        run_id=args.run_id,
        output_events_path=args.out_events,
        output_video_path=args.out_video,
        snapshots_dir=args.snapshots_dir,
        max_seconds=args.max_seconds,
    )
    output_summary: dict[str, object] = {"pipeline": asdict(stats)}

    if args.out_analytics is not None or args.out_heatmap is not None:
        acfg = AnalyticsConfig(min_choice_opportunities=args.min_choice_opportunities)
        report = compute_table_analytics(
            cam_cfg,
            events,
            window_start_ms=0,
            window_end_ms=stats.video_duration_ms,
            analytics_config=acfg,
            run_id=args.run_id,
        )
        if args.out_analytics is not None:
            write_analytics_report(report, args.out_analytics)
        if args.out_heatmap is not None:
            bg = None
            cap = cv2.VideoCapture(str(video_path))
            if cap.isOpened():
                ok, frame = cap.read()
                if ok:
                    bg = frame
                cap.release()
            render_seating_heatmap_png(report, args.out_heatmap, background_frame=bg)
        output_summary["location_flags"] = {
            "flagged_for_location_inspection": report.flagged_for_location_inspection,
            "observing_for_location_issues": report.observing_for_location_issues,
        }

    print(json.dumps(output_summary, indent=2))


if __name__ == "__main__":
    main()
