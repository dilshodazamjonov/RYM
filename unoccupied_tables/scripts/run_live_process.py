"""Live restaurant table-monitoring process CLI for Dilshod's web app & backend.

Supports automatic clean-reference extraction from:
  1. --reference-video <12am_or_quiet.mp4>  (earliest 12 AM / low-occupancy recording)
  2. --reference-frame <clean_12am.jpg>     (single empty-room snapshot)
  3. --auto-reference                       (extracts cleanest / fewest-people frames per table from the input video)

Streams strict Dilshod-contract events to --out-events (JSONL), live occupied /
emptied / needs-cleaning notifications to --out-notifications (+ optional stdout),
live floor status to --out-live-state, and offline analytics to --out-analytics.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

from dotenv import load_dotenv

from delever_vision.analytics import AnalyticsConfig
from delever_vision.config import CameraConfig
from delever_vision.detector import (
    CleanTableModelDetector,
    CocoYoloTableDetector,
    HybridCctvTableDetector,
    TableCropClassifierDetector,
    describe_detector_stages,
)
from delever_vision.live_process import run_live_table_process
from delever_vision.reference_builder import (
    build_reference_from_image,
    build_reference_from_video,
)


def main() -> None:
    load_dotenv()
    parser = argparse.ArgumentParser(
        description="Run live table monitoring process (auto 12 AM/quiet reference -> occupied/emptied/dirty stream -> offline analytics)."
    )
    parser.add_argument("--config", type=Path, required=True, help="Camera config JSON")
    parser.add_argument("--video", type=Path, default=None, help="Override video_path from config")
    parser.add_argument("--run-id", type=str, default="live_demo", help="Deterministic run_id")
    parser.add_argument(
        "--backend",
        choices=["cctv_live", "hybrid_cctv", "crop_cls", "coco", "clean_table"],
        default="cctv_live",
        help="Detector backend (default: cctv_live = COCO-960 people + clean-reference diff + YOLO-World tableware)",
    )
    parser.add_argument("--weights", type=str, default=None, help="Primary model weights path")
    parser.add_argument(
        "--tableware-weights",
        type=str,
        default="data/models/yolov8s-worldv2-tableware.pt",
        help="Offline YOLO-World tableware weights for hybrid_cctv",
    )
    parser.add_argument(
        "--person-weights",
        type=str,
        default="data/models/yolo11n.pt",
        help="COCO YOLO weights used to count people when auto-picking quiet reference frames",
    )

    # Clean reference modes (12 AM / quiet video, snapshot, or auto from input video)
    ref_group = parser.add_mutually_exclusive_group()
    ref_group.add_argument(
        "--reference-video",
        type=Path,
        default=None,
        help="Earliest 12 AM / quiet recording used to auto-extract clean tabletop references",
    )
    ref_group.add_argument(
        "--reference-frame",
        type=Path,
        default=None,
        help="Single clean/empty room snapshot (e.g. 12 AM frame)",
    )
    ref_group.add_argument(
        "--auto-reference",
        action="store_true",
        help="Automatically find the fewest-people / cleanest frames per table from the input video",
    )
    parser.add_argument(
        "--reference-dir",
        type=Path,
        default=None,
        help="Optional directory to save extracted clean reference crops + reference_manifest.json",
    )
    parser.add_argument("--change-threshold", type=float, default=0.34)
    parser.add_argument(
        "--disable-dirty",
        action="store_true",
        help="Disable dirty/cleaning alerts system-wide (track occupied/clear/unknown only)",
    )
    parser.add_argument(
        "--disable-dirty-table",
        type=str,
        action="append",
        default=[],
        help="Disable dirty detection for a specific table_id (repeatable, e.g. --disable-dirty-table T06)",
    )

    # Live outputs for Dilshod's site/backend
    parser.add_argument("--out-events", type=Path, required=True, help="Dilshod-contract JSONL output")
    parser.add_argument(
        "--out-manifest",
        type=Path,
        default=None,
        help="Run manifest (contract 1.1: recording identity + ts convention). "
        "Default: <out-events stem>.manifest.json next to the events file",
    )
    parser.add_argument("--out-notifications", type=Path, default=None, help="Live notifications JSONL")
    parser.add_argument("--out-live-state", type=Path, default=None, help="Live floor status JSON")
    parser.add_argument("--out-video", type=Path, default=None, help="Optional annotated MP4 clip")
    parser.add_argument("--snapshots-dir", type=Path, default=None, help="Optional tabletop crops dir")
    parser.add_argument("--stream-stdout", action="store_true", help="Print live notifications NDJSON to stdout")
    parser.add_argument("--realtime-pace", action="store_true", help="Pace emission to video clock for live site demos")
    parser.add_argument(
        "--demo-fast-timers",
        action="store_true",
        help="Use shorter transition timers (enter=3s, absence=4s, alert=8s) for short <60s web demo clips",
    )
    parser.add_argument("--max-seconds", type=float, default=None, help="Optional clip cap (seconds)")

    # Offline post-run analytics (not live)
    parser.add_argument("--out-analytics", type=Path, default=None, help="Offline shift analytics JSON")
    parser.add_argument("--out-heatmap", type=Path, default=None, help="Offline seating heatmap PNG")
    parser.add_argument(
        "--compare-events",
        type=Path,
        action="append",
        default=[],
        help="Previous shift JSONL(s) for multi-case location comparison",
    )
    args = parser.parse_args()

    cam_cfg = CameraConfig.from_json_file(args.config)
    if args.disable_dirty:
        cam_cfg.thresholds = cam_cfg.thresholds.model_copy(
            update={"enable_dirty_detection": False}
        )
    if args.disable_dirty_table:
        disabled_set = set(args.disable_dirty_table)
        for tbl in cam_cfg.tables:
            if tbl.table_id in disabled_set:
                tbl.monitor_dirty = False
    if args.demo_fast_timers:
        cam_cfg.thresholds = cam_cfg.thresholds.model_copy(
            update={
                "occupied_enter_ms": 3000,
                "absence_grace_ms": 4000,
                "clear_confirm_ms": 3000,
                "cleaning_alert_delay_ms": 8000,
            }
        )
    video_path = args.video or Path(cam_cfg.video_path)

    # Step 1: Build clean reference scorer (12 AM / quiet video, photo, or auto from input video)
    ref_summary: dict[str, object] | None = None
    change_scorer = None

    if args.reference_frame is not None:
        ref_res = build_reference_from_image(
            cam_cfg,
            args.reference_frame,
            change_threshold=args.change_threshold,
            save_dir=args.reference_dir,
        )
        change_scorer = ref_res.scorer
        ref_summary = {
            "source_mode": ref_res.source_mode,
            "tables": [asdict(t) for t in ref_res.tables],
        }
    elif args.reference_video is not None or args.auto_reference:
        ref_src = args.reference_video if args.reference_video is not None else video_path
        mode = "reference_video" if args.reference_video is not None else "auto_from_video"
        person_det = (
            CocoYoloTableDetector(weights=args.person_weights, imgsz=960)
            if Path(args.person_weights).exists()
            else None
        )
        cls_w = args.weights or "weights/table_crop_yolo11s_cls.pt"
        cls_det = (
            TableCropClassifierDetector(weights=cls_w)
            if args.backend in {"hybrid_cctv", "crop_cls"} and Path(cls_w).exists()
            else None
        )
        ref_res = build_reference_from_video(
            cam_cfg,
            ref_src,
            source_mode=mode,
            person_detector=person_det,
            cls_detector=cls_det,
            change_threshold=args.change_threshold,
            save_dir=args.reference_dir,
        )
        change_scorer = ref_res.scorer
        ref_summary = {
            "source_mode": ref_res.source_mode,
            "quietest_frame_ts_ms": ref_res.quietest_frame_ts_ms,
            "quietest_frame_people_count": ref_res.quietest_frame_people_count,
            "tables": [asdict(t) for t in ref_res.tables],
        }

    # Step 2: Build detector
    if args.backend == "cctv_live":
        coco_w = args.weights or args.person_weights
        tw_p = Path(args.tableware_weights)
        detector = CocoYoloTableDetector(
            weights=coco_w,
            person_conf=0.30,
            dish_conf=0.40,
            imgsz=960,
            change_scorer=change_scorer,
            tableware_weights=tw_p if tw_p.exists() else None,
            tableware_conf=0.45,
        )
    elif args.backend == "hybrid_cctv":
        occ_w = args.weights or "weights/table_crop_yolo11s_cls.pt"
        tw_p = Path(args.tableware_weights)
        if tw_p.exists():
            detector = HybridCctvTableDetector(
                occ_cls_weights=occ_w,
                tableware_weights=tw_p,
                change_scorer=change_scorer,
            )
        else:
            detector = TableCropClassifierDetector(weights=occ_w, change_scorer=change_scorer)
    elif args.backend == "crop_cls":
        cls_w = args.weights or "weights/table_crop_yolo11s_cls.pt"
        detector = TableCropClassifierDetector(weights=cls_w, change_scorer=change_scorer)
    elif args.backend == "coco":
        coco_w = args.weights or "data/models/yolo11n.pt"
        detector = CocoYoloTableDetector(weights=coco_w, change_scorer=change_scorer)
    else:
        tab_w = args.weights or "weights/table_state_yolo11n.pt"
        detector = CleanTableModelDetector(weights=tab_w)

    # Say which stages actually run: a missing optional model never passes for the full detector.
    stages = describe_detector_stages(
        args.backend, detector, tableware_weights=args.tableware_weights
    )
    for warning in stages["warnings"]:
        print(f"WARNING: {warning}", file=sys.stderr, flush=True)

    # Step 3: Stream video -> live events/notifications -> offline analytics
    result = run_live_table_process(
        video_path=video_path,
        camera_config=cam_cfg,
        detector=detector,
        run_id=args.run_id,
        output_events_path=args.out_events,
        output_notifications_path=args.out_notifications,
        output_live_state_path=args.out_live_state,
        output_video_path=args.out_video,
        output_analytics_path=args.out_analytics,
        output_heatmap_path=args.out_heatmap,
        compare_previous_events=args.compare_events or None,
        analytics_config=AnalyticsConfig(),
        snapshots_dir=args.snapshots_dir,
        stream_stdout=args.stream_stdout,
        realtime_pace=args.realtime_pace,
        max_seconds=args.max_seconds,
        output_manifest_path=args.out_manifest
        or args.out_events.with_name(args.out_events.stem + ".manifest.json"),
        config_path=args.config,
    )

    summary: dict[str, object] = {
        "reference": ref_summary,
        "pipeline": asdict(result.stats),
        "notifications_emitted": len(result.notifications),
        "stages": stages,
    }
    if result.analytics is not None:
        summary["offline_analytics"] = {
            "cases_compared": result.analytics.cases_compared,
            "flagged_for_location_inspection": result.analytics.flagged_for_location_inspection,
            "observing_for_location_issues": result.analytics.observing_for_location_issues,
            "low_attention_seats": [
                s.model_dump() for s in result.analytics.low_attention_seats
            ],
        }
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
