"""CLI for Task 1: download Clean Table v4 + Restaurant FOH V1, deduplicate, scene-split, freeze test."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from dotenv import load_dotenv

from delever_vision.dataset_prep import (
    download_roboflow_datasets,
    prepare_and_freeze_datasets,
)


def main() -> None:
    load_dotenv()
    parser = argparse.ArgumentParser(
        description="Download, deduplicate, scene-split, and freeze Clean Table v4 + Restaurant FOH V1."
    )
    parser.add_argument(
        "--raw-dir",
        type=Path,
        default=Path("data/raw"),
        help="Directory for raw Roboflow exports",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path("data/prepared"),
        help="Output directory for unified deduplicated dataset and frozen test manifest",
    )
    parser.add_argument(
        "--skip-download",
        action="store_true",
        help="Use existing local exports under --raw-dir/clean_table_v4 and --raw-dir/restaurant_foh_v1",
    )
    parser.add_argument(
        "--phash-threshold",
        type=int,
        default=2,
        help="Max pHash Hamming distance to treat two same-label images as near-duplicates",
    )
    parser.add_argument(
        "--force-unfreeze",
        action="store_true",
        help="Overwrite an existing frozen_test_manifest.json (avoid after tuning!)",
    )
    args = parser.parse_args()

    if args.skip_download:
        dataset_dirs = {}
        for name in ("clean_table_v4", "restaurant_foh_v1"):
            candidate = args.raw_dir / name
            if (candidate / "data.yaml").exists():
                dataset_dirs[name] = candidate
        if not dataset_dirs:
            raise FileNotFoundError(
                f"No dataset with data.yaml found under {args.raw_dir}. "
                "Run without --skip-download (with ROBOFLOW_API_KEY) or extract exports there."
            )
    else:
        dataset_dirs = download_roboflow_datasets(args.raw_dir)

    report = prepare_and_freeze_datasets(
        dataset_dirs=dataset_dirs,
        output_dir=args.out_dir,
        phash_max_dist=args.phash_threshold,
        force_unfreeze=args.force_unfreeze,
    )
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
