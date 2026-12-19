"""`python -m delever_visitors.vision.visitor_events {validate-config,process,summarize,annotate}`.

Exit codes: 0 success, 2 usage error, 3 invalid input or configuration,
4 output already exists.
"""

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from delever_visitors.core.errors import DeleverVisitorsError
from delever_visitors.core.settings import load_settings
from delever_visitors.vision.frames import require_identifier
from delever_visitors.vision.visitor_events.config import load_camera_config
from delever_visitors.vision.visitor_events.errors import (
    CameraConfigError,
    VisitorEventsInputError,
    VisitorEventsOutputExistsError,
)
from delever_visitors.vision.visitor_events.export import (
    VisitorEventPaths,
    process_tracking_file,
    update_report,
)


def _path(value: str) -> Path:
    return Path(value).expanduser().resolve()


def _identifier(value: str) -> str:
    try:
        return require_identifier("run_id", value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m delever_visitors.vision.visitor_events",
        description="Visitor counting, zones, queues and journeys from tracking JSONL (Stage 4B).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    validate = sub.add_parser("validate-config", help="validate a camera configuration")
    validate.add_argument("--config", type=_path, required=True)

    process = sub.add_parser("process", help="process a tracking JSONL file")
    process.add_argument("--tracks", type=_path, required=True, help="tracks/<run>/<cam>.jsonl")
    process.add_argument("--config", type=_path, required=True)
    process.add_argument("--run-id", type=_identifier, required=True, help="new visitor run ID")
    process.add_argument("--output-dir", type=_path, default=None, help="default: outputs/")
    process.add_argument("--video", type=_path, default=None, help="also write annotated.mp4")
    process.add_argument("--timestamps", choices=("auto", "frame_index"), default="auto")
    process.add_argument("--overwrite", action="store_true")
    process.add_argument(
        "--allow-unverified-input",
        action="store_true",
        help="process tracking files without a completed tracking report",
    )

    summarize = sub.add_parser("summarize", help="print the key results of a processed run")
    summarize.add_argument("--report", type=_path, default=None)
    summarize.add_argument("--run-id", type=_identifier, default=None)
    summarize.add_argument("--camera-id", default=None)
    summarize.add_argument("--output-dir", type=_path, default=None)

    annotate = sub.add_parser("annotate", help="write an annotated verification video")
    annotate.add_argument("--tracks", type=_path, required=True)
    annotate.add_argument("--config", type=_path, required=True)
    annotate.add_argument("--video", type=_path, required=True)
    annotate.add_argument("--run-id", type=_identifier, required=True)
    annotate.add_argument("--output", type=_path, required=True, help="output .mp4 path")
    annotate.add_argument("--timestamps", choices=("auto", "frame_index"), default="auto")
    annotate.add_argument("--overwrite", action="store_true")
    return parser


def _output_root(value: Path | None) -> Path:
    return value if value is not None else load_settings().output_dir


def _summary(report: dict[str, object]) -> dict[str, object]:
    counts = report.get("counts")
    queue = report.get("queue")
    durations = report.get("durations")
    c = counts if isinstance(counts, dict) else {}
    q = queue if isinstance(queue, dict) else {}
    d = durations if isinstance(durations, dict) else {}
    keys = (
        "confirmed_entries",
        "confirmed_exits",
        "uncertain_entry_candidates",
        "uncertain_exit_candidates",
        "sessions",
        "completed_visits",
        "completed_visits_with_counter_interaction",
        "completed_visits_without_counter_interaction",
        "incomplete_sessions",
        "observed_counter_interaction_rate",
        "potentially_unserved_departures",
        "counter_interactions",
    )
    return {
        "run_id": report.get("run_id"),
        "camera_id": report.get("camera_id"),
        "status": report.get("status"),
        **{key: c.get(key) for key in keys},
        "queue": {k: q.get(k) for k in ("zones", "outcomes", "observed_wait_durations")},
        "completed_visit_duration": d.get("completed_visit"),
        "warnings": report.get("warnings"),
    }


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "validate-config":
            config = load_camera_config(args.config)
            print(json.dumps(json.loads(config.model_dump_json()), indent=2))
            print(
                f"OK: camera {config.camera_id}, status {config.status}, "
                f"{len(config.active_gates)} active gates "
                f"({len(config.counting_gates)} counting), {len(config.zones)} zones",
                file=sys.stderr,
            )
            return 0
        if args.command == "process":
            config = load_camera_config(args.config)
            result = process_tracking_file(
                tracks_path=args.tracks,
                config=config,
                config_path=args.config,
                run_id=args.run_id,
                output_root=_output_root(args.output_dir),
                overwrite=args.overwrite,
                allow_unverified_input=args.allow_unverified_input,
            )
            if args.video is not None:
                from delever_visitors.vision.visitor_events.annotate import (
                    render_annotated_video,
                )

                video = render_annotated_video(
                    tracks_path=args.tracks,
                    video_path=args.video,
                    config=config,
                    run_id=args.run_id,
                    output_path=result.directory / "annotated.mp4",
                    timestamp_mode=args.timestamps,
                )
                update_report(result.directory / "report.json", {"annotation": video})
            print(json.dumps(_summary(result.report), indent=2))
            print(f"Outputs: {result.directory}", file=sys.stderr)
            return 0
        if args.command == "summarize":
            if args.report is not None:
                report_path = args.report
            elif args.run_id and args.camera_id:
                paths = VisitorEventPaths(
                    _output_root(args.output_dir), args.run_id, args.camera_id
                )
                report_path = paths.report
            else:
                print("summarize needs --report or --run-id with --camera-id", file=sys.stderr)
                return 2
            if not report_path.is_file():
                print(f"Report not found: {report_path}", file=sys.stderr)
                return 3
            report = json.loads(report_path.read_text(encoding="utf-8"))
            print(json.dumps(_summary(report), indent=2))
            return 0
        # annotate
        from delever_visitors.vision.visitor_events.annotate import render_annotated_video

        config = load_camera_config(args.config)
        summary = render_annotated_video(
            tracks_path=args.tracks,
            video_path=args.video,
            config=config,
            run_id=args.run_id,
            output_path=args.output,
            timestamp_mode=args.timestamps,
            overwrite=args.overwrite,
        )
        print(json.dumps(summary, indent=2))
        return 0
    except VisitorEventsOutputExistsError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 4
    except (CameraConfigError, VisitorEventsInputError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 3
    except DeleverVisitorsError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 3
