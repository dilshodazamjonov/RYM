"""Stage 4A.1 experiment CLI (isolated from the production `track` / `track-replay`).

    python -m delever_visitors.vision.experiments doorway-track --video V --camera-id G421 \
        --run-id R --weights models/visitors/yolo11n.pt \
        --gate-config config/cameras/visitor_events/G421.json --gate glass_right \
        [--pad-x 0.08 --head-room 0.40 --pad-bottom 0.15 --imgsz 960] [--annotate]

    python -m delever_visitors.vision.experiments tracker-replay --observations O.jsonl --run-id R \
        [--gmc none] [--reid-model models/visitors/yolo11n.pt --video V]

`tracker-replay` always uses BoT-SORT (there is no `--tracker` option).

Both write the ordinary Stage 4A outputs (observations, tracks, summaries,
tracking report), plus `reports/<run>/<camera>.experiment.json` describing the
experiment. Existing outputs are never overwritten.
"""

import argparse
import json
import sys
import threading
from dataclasses import asdict
from pathlib import Path
from typing import Any

from delever_visitors.vision.experiments.doorway import (
    CropDetector,
    crop_from_gate,
    gate_points,
)
from delever_visitors.vision.experiments.trackers import (
    BotSortOptions,
    BotSortTracker,
    FrameCapturingSource,
    FrameHolder,
)
from delever_visitors.vision.sampling import SamplingConfig
from delever_visitors.vision.tracking.config import TrackingConfig


def _tracking_config(args: argparse.Namespace) -> TrackingConfig:
    return TrackingConfig(match_threshold=args.match_thresh, lost_track_ms=args.lost_track_ms)


def _write_sidecar(output_dir: Path, run_id: str, camera_id: str, data: dict[str, Any]) -> Path:
    path = output_dir / "reports" / run_id / f"{camera_id}.experiment.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2, default=str)
        handle.write("\n")
    return path


def doorway_track(args: argparse.Namespace) -> int:
    from delever_visitors.vision.detection.yolo import DetectorConfig, YoloPersonDetector
    from delever_visitors.vision.tracking.run import VideoTrackingJob, run_tracking_video
    from delever_visitors.vision.worker import DetectionJob, SourceSpec

    region = crop_from_gate(
        gate_points(args.gate_config, args.gate),
        pad_x=args.pad_x,
        head_room=args.head_room,
        pad_bottom=args.pad_bottom,
    )
    detector_config = DetectorConfig(
        weights=args.weights, device="cpu", confidence=args.conf, image_size=args.imgsz
    )
    detector = CropDetector(
        YoloPersonDetector.load(detector_config),
        region,
        drop_crop_clipped=not args.keep_crop_clipped,
    )
    job = VideoTrackingJob(
        detection=DetectionJob(
            run_id=args.run_id,
            camera_id=args.camera_id,
            source=SourceSpec("file", str(args.video)),
            sampling=SamplingConfig(
                target_fps=args.target_fps, start_ms=args.start_ms, end_ms=args.end_ms
            ),
            detector=detector_config,
            output_dir=args.output_dir,
        ),
        tracking=_tracking_config(args),
        annotate=args.annotate,
    )
    report = run_tracking_video(job, detector=detector)
    _write_sidecar(
        args.output_dir,
        args.run_id,
        args.camera_id,
        {
            "experiment": "doorway_crop",
            "gate_config": str(args.gate_config),
            "gate": args.gate,
            "padding": {"x": args.pad_x, "head_room": args.head_room, "bottom": args.pad_bottom},
            "crop_normalised": asdict(region),
            "crop_pixels": region.pixels(1920, 1072),
            "inference_image_size": args.imgsz,
            "detector_confidence": args.conf,
            "drop_crop_clipped": not args.keep_crop_clipped,
            "boxes_kept": detector.kept,
            "boxes_dropped_crop_clipped": detector.dropped_crop_clipped,
            "tracking_status": report.status,
        },
    )
    print(json.dumps({"status": report.status, "counts": report.counts.model_dump()}, indent=1))
    return 0 if report.status == "completed" else 1


def tracker_replay(args: argparse.Namespace) -> int:
    from delever_visitors.vision.sources.recorded import RecordedVideoSource
    from delever_visitors.vision.tracking.run import ReplayJob, run_tracking_replay

    options = BotSortOptions(
        gmc_method=args.gmc,
        reid_model=args.reid_model,
        proximity_threshold=args.proximity,
        appearance_threshold=args.appearance,
    )
    holder = FrameHolder()
    source = None
    if options.needs_frames:
        if args.video is None:
            raise SystemExit("--video is needed for Re-ID or motion compensation")
        source = FrameCapturingSource(
            RecordedVideoSource(args.video, run_id=args.run_id, camera_id=args.camera_id),
            holder,
        )

    def factory(config: TrackingConfig, camera_id: str) -> BotSortTracker:
        return BotSortTracker(config, camera_id=camera_id, options=options, frames=holder)

    job = ReplayJob(
        run_id=args.run_id,
        observations=args.observations,
        tracking=_tracking_config(args),
        sampling=SamplingConfig(target_fps=None, start_ms=args.start_ms, end_ms=args.end_ms),
        output_dir=args.output_dir,
        camera_id=args.camera_id,
    )
    report = run_tracking_replay(
        job, tracker_factory=factory, source=source, cancel=threading.Event()
    )
    _write_sidecar(
        args.output_dir,
        args.run_id,
        args.camera_id,
        {
            "experiment": "tracker_replay",
            "tracker": report.parameters.implementation,
            "observations": str(args.observations),
            "video_for_frames": str(args.video) if source else None,
            "tracking_status": report.status,
        },
    )
    print(json.dumps({"status": report.status, "counts": report.counts.model_dump()}, indent=1))
    return 0 if report.status == "completed" else 1


def fuse(args: argparse.Namespace) -> int:
    from delever_visitors.domain.frame_observations import dump_frame_record
    from delever_visitors.vision.experiments.doorway import (
        CropRegion,
        fuse_records,
        inner_region,
    )
    from delever_visitors.vision.export.observations import AtomicJsonlWriter
    from delever_visitors.vision.tracking.run import read_frame_records

    crop = json.loads(args.door_report.read_text(encoding="utf-8"))["crop_normalised"]
    inner = inner_region(CropRegion(**crop), args.margin)
    out = args.output_dir / "observations" / args.run_id / f"{args.camera_id}.jsonl"
    out.parent.mkdir(parents=True, exist_ok=True)
    partial = out.with_name(out.name + ".partial")
    globals_ = read_frame_records(args.global_observations)
    doors = read_frame_records(args.door_observations)
    counts = {"frames": 0, "door_used": 0}
    with AtomicJsonlWriter(out, partial) as writer:
        for global_record, door_record in zip(globals_, doors, strict=True):
            fused = fuse_records(global_record, door_record, inner, run_id=args.run_id)
            writer.write(dump_frame_record(fused))
            counts["frames"] += 1
            counts["door_used"] += sum(1 for d in fused.detections if d in door_record.detections)
        writer.finalize()
    _write_sidecar(
        args.output_dir,
        args.run_id,
        args.camera_id,
        {
            "experiment": "fused_observations",
            "global_observations": str(args.global_observations),
            "door_observations": str(args.door_observations),
            "crop_normalised": crop,
            "inner_margin": args.margin,
            "inner_region": asdict(inner),
            "frames": counts["frames"],
            "door_detections_used": counts["door_used"],
        },
    )
    print(json.dumps(counts))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m delever_visitors.vision.experiments")
    commands = parser.add_subparsers(dest="command", required=True)

    def common(sub: argparse.ArgumentParser) -> None:
        sub.add_argument("--camera-id", default="G421")
        sub.add_argument("--run-id", required=True)
        sub.add_argument("--start-ms", type=int)
        sub.add_argument("--end-ms", type=int)
        sub.add_argument("--match-thresh", type=float, default=0.80)
        sub.add_argument("--lost-track-ms", type=int, default=3000)
        sub.add_argument("--output-dir", type=Path, default=Path("outputs"))

    door = commands.add_parser("doorway-track", help="detect in a doorway crop, then track")
    common(door)
    door.add_argument("--video", type=Path, required=True)
    door.add_argument("--weights", type=Path, required=True)
    door.add_argument("--gate-config", type=Path, required=True)
    door.add_argument("--gate", default="glass_right")
    door.add_argument("--pad-x", type=float, default=0.08)
    door.add_argument("--head-room", type=float, default=0.40)
    door.add_argument("--pad-bottom", type=float, default=0.15)
    door.add_argument("--imgsz", type=int, default=960)
    door.add_argument("--conf", type=float, default=0.10)
    door.add_argument("--target-fps", type=float, default=10.0)
    door.add_argument("--keep-crop-clipped", action="store_true")
    door.add_argument("--annotate", action="store_true")
    door.set_defaults(handler=doorway_track)

    replay = commands.add_parser("tracker-replay", help="replay detections with BoT-SORT")
    common(replay)
    replay.add_argument("--observations", type=Path, required=True)
    replay.add_argument("--video", type=Path)
    replay.add_argument(
        "--gmc", choices=("none", "sparseOptFlow", "orb", "sift", "ecc"), default="none"
    )
    replay.add_argument("--reid-model", type=Path)
    replay.add_argument("--proximity", type=float, default=0.5)
    replay.add_argument("--appearance", type=float, default=0.8)
    replay.set_defaults(handler=tracker_replay)

    fused = commands.add_parser(
        "fuse", help="global boxes outside the doorway crop + doorway boxes inside it"
    )
    fused.add_argument("--camera-id", default="G421")
    fused.add_argument("--run-id", required=True)
    fused.add_argument("--global-observations", type=Path, required=True)
    fused.add_argument("--door-observations", type=Path, required=True)
    fused.add_argument("--door-report", type=Path, required=True, help="<run>.experiment.json")
    fused.add_argument("--margin", type=float, default=0.03)
    fused.add_argument("--output-dir", type=Path, default=Path("outputs"))
    fused.set_defaults(handler=fuse)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    result: int = args.handler(args)
    return result


if __name__ == "__main__":
    sys.exit(main())
