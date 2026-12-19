"""CLI for Task 3: run COCO YOLO and Clean Table baselines on frozen test split and reserved clips."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from dotenv import load_dotenv

from delever_vision.config import CameraConfig
from delever_vision.detector import (
    BaseTableDetector,
    CleanTableModelDetector,
    CocoYoloTableDetector,
    DecoupledTableClassifierDetector,
    TableCropClassifierDetector,
)
from delever_vision.evaluate import (
    evaluate_on_frozen_test_split,
    evaluate_on_reserved_clips,
)


def main() -> None:
    load_dotenv()
    parser = argparse.ArgumentParser(
        description="Compare COCO YOLO and Clean Table baselines before fine-tuning."
    )
    parser.add_argument(
        "--prepared-dir",
        type=Path,
        default=Path("data/prepared"),
        help="Directory containing frozen_test_manifest.json",
    )
    parser.add_argument(
        "--configs-dir",
        type=Path,
        default=Path("configs/clips"),
        help="Directory containing per-clip camera config JSON files",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path("data/baselines"),
        help="Directory for baseline comparison reports and JSONL outputs",
    )
    parser.add_argument(
        "--coco-weights",
        type=str,
        default="yolo11n.pt",
        help="COCO-pretrained YOLO weights",
    )
    parser.add_argument(
        "--clean-table-weights",
        type=Path,
        action="append",
        default=[],
        help="Optional local YOLO detector weights (repeatable to compare multiple models)",
    )
    parser.add_argument(
        "--crop-cls-weights",
        type=Path,
        action="append",
        default=[],
        help="Optional local YOLO-cls table-crop classifier weights (repeatable)",
    )
    parser.add_argument(
        "--dirty-prob-threshold",
        type=float,
        default=0.35,
        help="Dirty probability threshold for crop/decoupled classifiers",
    )
    parser.add_argument(
        "--decoupled-occ-weights",
        type=Path,
        default=None,
        help="Stage-1 binary occupancy classifier weights (occupied vs unoccupied)",
    )
    parser.add_argument(
        "--decoupled-dirty-weights",
        type=Path,
        default=None,
        help="Stage-2 binary cleanliness classifier weights (clear vs dirty)",
    )
    parser.add_argument(
        "--max-test-images",
        type=int,
        default=None,
        help="Optional cap on frozen test images (useful for quick smoke tests)",
    )
    parser.add_argument(
        "--include-dev-clips",
        action="store_true",
        help="Evaluate all configured clips instead of only split=='eval' reserved clips",
    )
    args = parser.parse_args()

    detectors: list[BaseTableDetector] = [
        CocoYoloTableDetector(weights=args.coco_weights)
    ]

    for w_path in args.clean_table_weights:
        detectors.append(CleanTableModelDetector(weights=w_path))

    for cls_path in args.crop_cls_weights:
        detectors.append(
            TableCropClassifierDetector(
                weights=cls_path, dirty_prob_threshold=args.dirty_prob_threshold
            )
        )

    if args.decoupled_occ_weights is not None and args.decoupled_dirty_weights is not None:
        detectors.append(
            DecoupledTableClassifierDetector(
                occ_weights=args.decoupled_occ_weights,
                dirty_weights=args.decoupled_dirty_weights,
                dirty_threshold=args.dirty_prob_threshold,
            )
        )

    if (
        not args.clean_table_weights
        and not args.crop_cls_weights
        and args.decoupled_occ_weights is None
    ):
        if os.environ.get("ROBOFLOW_API_KEY"):
            detectors.append(CleanTableModelDetector(roboflow_model_id="rohith-vr9nb/clean-table/4"))
        else:
            print(
                "[WARN] No --clean-table-weights, --crop-cls-weights, or ROBOFLOW_API_KEY set; "
                "running COCO YOLO baseline only."
            )

    args.out_dir.mkdir(parents=True, exist_ok=True)
    report: dict[str, object] = {}

    if (args.prepared_dir / "frozen_test_manifest.json").exists():
        print("Evaluating baselines on frozen test split...")
        report["frozen_test_split"] = evaluate_on_frozen_test_split(
            args.prepared_dir, detectors, max_images=args.max_test_images
        )
    else:
        print(f"[SKIP] No frozen test split found at {args.prepared_dir / 'frozen_test_manifest.json'}")

    clip_configs: list[tuple[Path, CameraConfig]] = []
    if args.configs_dir.exists():
        for cfg_path in sorted(args.configs_dir.glob("*.json")):
            cam_cfg = CameraConfig.from_json_file(cfg_path)
            if not args.include_dev_clips and cam_cfg.split != "eval":
                continue
            vid_path = Path(cam_cfg.video_path)
            if vid_path.exists():
                clip_configs.append((vid_path, cam_cfg))

    if clip_configs:
        print(f"Evaluating baselines on {len(clip_configs)} clip(s)...")
        report["reserved_clips"] = evaluate_on_reserved_clips(
            clip_configs, detectors, args.out_dir / "clip_runs"
        )
    else:
        print(f"[SKIP] No reserved eval clips with existing videos found under {args.configs_dir}")

    report_path = args.out_dir / "baseline_comparison.json"
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"Saved baseline comparison to {report_path}")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
