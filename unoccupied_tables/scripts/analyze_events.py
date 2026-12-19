"""Standalone CLI to compute table utilization, multi-case location flags, and seating heatmap."""

from __future__ import annotations

import argparse
from pathlib import Path

import cv2

from delever_vision.analytics import (
    AnalyticsConfig,
    compute_multi_run_analytics,
    compute_table_analytics,
    render_seating_heatmap_png,
    write_analytics_report,
)
from delever_vision.config import CameraConfig
from delever_vision.events import read_events_jsonl


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Analyze one or multiple table JSONL runs for utilization, cleaning delays, and multi-case location flags."
    )
    parser.add_argument("--config", type=Path, required=True, help="Camera config JSON")
    parser.add_argument(
        "--events",
        type=Path,
        action="append",
        required=True,
        help="Input table events JSONL (repeat --events to compare multiple cases/shifts)",
    )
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
    parser.add_argument("--min-comparable-cases", type=int, default=2)
    parser.add_argument("--min-seating-visit-s", type=float, default=60.0)
    parser.add_argument("--min-observed-min", type=float, default=30.0)
    args = parser.parse_args()

    cam_cfg = CameraConfig.from_json_file(args.config)
    acfg = AnalyticsConfig(
        min_choice_opportunities=args.min_choice_opportunities,
        min_comparable_cases=args.min_comparable_cases,
        min_seating_visit_ms=int(round(args.min_seating_visit_s * 1000.0)),
        min_observed_ms_for_idle_flag=int(round(args.min_observed_min * 60000.0)),
    )

    if len(args.events) == 1:
        events = read_events_jsonl(args.events[0])
        report = compute_table_analytics(
            cam_cfg,
            events,
            window_start_ms=0,
            window_end_ms=args.window_end_ms,
            analytics_config=acfg,
        )
    else:
        runs = []
        for idx, ev_path in enumerate(args.events, start=1):
            ev_list = read_events_jsonl(ev_path)
            rid = ev_list[0].run_id if ev_list else f"case_{idx}"
            runs.append((rid, ev_list, args.window_end_ms))
        report = compute_multi_run_analytics(cam_cfg, runs, analytics_config=acfg)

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
