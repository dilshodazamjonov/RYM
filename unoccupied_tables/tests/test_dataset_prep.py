"""Tests for dataset deduplication, scene-grouped splitting, and frozen test manifest."""

from __future__ import annotations

import json
from pathlib import Path

import cv2
import numpy as np
import pytest
import yaml

from delever_vision.dataset_prep import (
    prepare_and_freeze_datasets,
    verify_frozen_test_manifest,
)


def _make_synthetic_scene_image(seed: int, noise_level: int = 0) -> np.ndarray:
    """Create a distinct deterministic synthetic scene image (128x128)."""
    rng = np.random.default_rng(seed)
    base = np.zeros((128, 128, 3), dtype=np.uint8)
    # Paint distinct large colored blocks per scene so pHash & bg vectors differ across scenes
    for r in range(4):
        for c in range(4):
            color = rng.integers(20, 235, size=3, dtype=np.uint8)
            base[r * 32 : (r + 1) * 32, c * 32 : (c + 1) * 32] = color
    if noise_level > 0:
        jitter = rng.integers(-noise_level, noise_level + 1, size=base.shape)
        base = np.clip(base.astype(np.int16) + jitter, 0, 255).astype(np.uint8)
    return base


def test_dedup_scene_split_and_freeze(tmp_path: Path) -> None:
    ds_dir = tmp_path / "raw" / "clean_table_v4"
    img_dir = ds_dir / "train" / "images"
    lbl_dir = ds_dir / "train" / "labels"
    img_dir.mkdir(parents=True)
    lbl_dir.mkdir(parents=True)

    (ds_dir / "data.yaml").write_text(
        yaml.safe_dump({"names": ["occupied", "unoccupied_clean", "unoccupied_dirty"]}),
        encoding="utf-8",
    )

    # Create 10 distinct scenes, 2 frames per scene, plus 2 exact/near duplicates
    for scene_idx in range(10):
        img = _make_synthetic_scene_image(seed=100 + scene_idx)
        cls_id = scene_idx % 3
        for frame_idx in range(2):
            # Make frame 1 slightly shifted/different brightness so it's same scene, not duplicate
            frame = img.copy()
            if frame_idx == 1:
                cv2.rectangle(frame, (10, 10), (70, 70), (250, 10, 10), -1)
            name = f"cafe_scene{scene_idx:02d}_frame_{frame_idx:02d}.rf.abc{scene_idx}{frame_idx}"
            cv2.imwrite(str(img_dir / f"{name}.jpg"), frame)
            (lbl_dir / f"{name}.txt").write_text(
                f"{cls_id} 0.5 0.5 0.3 0.3\n", encoding="utf-8"
            )

    # Add 1 exact duplicate and 1 near-duplicate (JPEG quality 75 + slight brightness shift)
    base0 = _make_synthetic_scene_image(seed=100)
    near_dup = np.clip(base0.astype(np.int16) + 4, 0, 255).astype(np.uint8)
    cv2.imwrite(str(img_dir / "dup_exact_001.jpg"), base0)
    (lbl_dir / "dup_exact_001.txt").write_text("0 0.5 0.5 0.3 0.3\n", encoding="utf-8")
    cv2.imwrite(
        str(img_dir / "dup_near_002.jpg"), near_dup, [int(cv2.IMWRITE_JPEG_QUALITY), 75]
    )
    (lbl_dir / "dup_near_002.txt").write_text("0 0.5 0.5 0.3 0.3\n", encoding="utf-8")

    out_dir = tmp_path / "prepared"
    report = prepare_and_freeze_datasets({"clean_table_v4": ds_dir}, out_dir)

    assert report["near_duplicates_removed"] >= 2
    assert report["splits"]["train"]["images"] > 0
    assert report["splits"]["val"]["images"] > 0
    assert report["splits"]["test"]["images"] > 0
    assert verify_frozen_test_manifest(out_dir) is True

    manifest = json.loads((out_dir / "frozen_test_manifest.json").read_text(encoding="utf-8"))
    assert manifest["frozen"] is True
    assert manifest["test_image_count"] > 0

    # Must refuse to overwrite frozen test split without force_unfreeze=True
    with pytest.raises(RuntimeError, match="Frozen test split already exists"):
        prepare_and_freeze_datasets({"clean_table_v4": ds_dir}, out_dir)
