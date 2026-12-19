"""CLI to run the table monitoring pipeline on a video clip and emit JSONL events."""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict
from pathlib import Path

from dotenv import load_dotenv

from delever_vision.config import CameraConfig
from delever_vision.detector import CleanTableModelDetector, CocoYoloTableDetector
from delever_vision.pipeline import run_video_pipeline


def main() -> None:
    load_dotenv()
    parser = argparse.ArgumentParser(description="Run table monitoring pipeline on a clip.")
    parser.add_argument("--config", type=Path, required=True, help="Path to camera config JSON")
    parser.add_argument("--video", type=Path, default=None, help="Override video_path from config")
    parser.add_argument("--run-id", type=str, default="demo1", help="Deterministic run_id")
    parser.add_argument(
        "--backend",
        choices=["coco", "clean_table"],
        default="clean_table",
        help="Detector backend (default: clean_table)",
    )
    parser.add_argument(
        "--weights",
        type=str,
        default=None,
        help="YOLO weights path (defaults to weights/table_state_yolo11n.pt for clean_table or data/models/yolo11n.pt for coco)",
    )
    parser.add_argument("--out-events", type=Path, required=True, help="Output JSONL path")
    parser.add_argument("--snapshots-dir", type=Path, default=None, help="Optional snapshot dir")
    parser.add_argument("--max-seconds", type=float, default=None, help="Optional clip duration cap")
    args = parser.parse_args()

    cam_cfg = CameraConfig.from_json_file(args.config)
    video_path = args.video or Path(cam_cfg.video_path)

    if args.backend == "coco":
        coco_weights = args.weights or "data/models/yolo11n.pt"
        detector = CocoYoloTableDetector(weights=coco_weights)
    else:
        table_weights = args.weights or "weights/table_state_yolo11n.pt"
        detector = CleanTableModelDetector(
            weights=table_weights if Path(table_weights).exists() else None
        )

    _, stats = run_video_pipeline(
        video_path=video_path,
        camera_config=cam_cfg,
        detector=detector,
        run_id=args.run_id,
        output_events_path=args.out_events,
        snapshots_dir=args.snapshots_dir,
        max_seconds=args.max_seconds,
    )
    print(json.dumps(asdict(stats), indent=2))


if __name__ == "__main__":
    main()
