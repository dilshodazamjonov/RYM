"""Standalone CLI to compute table utilization, location-issue flags, and seating heatmap from JSONL events."""

from __future__ import annotations

import argparse
from pathlib import Path

import cv2

from delever_vision.analytics import (
    AnalyticsConfig,
    compute_table_analytics,
    render_seating_heatmap_png,
    write_analytics_report,
)
from delever_vision.config import CameraConfig
from delever_vision.events import read_events_jsonl


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Analyze table JSONL events for utilization, cleaning delays, and underused-table location flags."
    )
    parser.add_argument("--config", type=Path, required=True, help="Camera config JSON")
    parser.add_argument("--events", type=Path, required=True, help="Input table events JSONL")
    parser.add_argument("--out-analytics", type=Path, required=True, help="Output analytics JSON")
    parser.add_argument("--out-heatmap", type=Path, default=None, help="Optional heatmap PNG")
    parser.add_argument(
        "--background",
        type=Path,
        default=None,
        help="Optional background frame image or video for heatmap overlay",
    )
    parser.add_argument("--window-end-ms", type=int, default=None, help="Optional end timestamp (ms)")
    parser.add_argument("--min-choice-opportunities", type=int, default=10)
    parser.add_argument("--min-observed-min", type=float, default=30.0)
    args = parser.parse_args()

    cam_cfg = CameraConfig.from_json_file(args.config)
    events = read_events_jsonl(args.events)
    acfg = AnalyticsConfig(
        min_choice_opportunities=args.min_choice_opportunities,
        min_observed_ms_for_idle_flag=int(round(args.min_observed_min * 60000.0)),
    )
    report = compute_table_analytics(
        cam_cfg,
        events,
        window_start_ms=0,
        window_end_ms=args.window_end_ms,
        analytics_config=acfg,
    )
    write_analytics_report(report, args.out_analytics)

    if args.out_heatmap is not None:
        bg = None
        if args.background is not None and args.background.exists():
            if args.background.suffix.lower() in {".mp4", ".avi", ".mov", ".mkv"}:
                cap = cv2.VideoCapture(str(args.background))
                if cap.isOpened():
                    ok, frame = cap.read()
                    if ok:
                        bg = frame
                    cap.release()
            else:
                bg = cv2.imread(str(args.background))
        render_seating_heatmap_png(
            report,
            args.out_heatmap,
            background_frame=bg,
            width=cam_cfg.resolution.width,
            height=cam_cfg.resolution.height,
        )

    print(report.model_dump_json(indent=2))


if __name__ == "__main__":
    main()
