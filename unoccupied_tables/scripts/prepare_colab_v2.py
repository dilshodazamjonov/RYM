r"""Build Colab L4 v2 training bundles targeting `dirty` table recall.

Strictly uses `data/prepared/train` and `data/prepared/val` ONLY.
The frozen `data/prepared/test` split is NEVER read or included.

Outputs under `data/colab/`:
1. `table_crops_colab.zip` — 224x224 per-table crops (`train/{occupied,clear,dirty}`
   with 8x geometric/photometric balancing on `dirty` + untouched `val/`).
2. `train_val_v2_oversampled_colab.zip` — full-frame YOLO detection dataset with
   `train_balanced.txt` repeating `dirty`-containing train images 6x for `yolo11s @ 960px`.
"""

from __future__ import annotations

import json
import zipfile
from collections import Counter
from pathlib import Path

import cv2
import numpy as np

from delever_vision.dataset_prep import UNIFIED_CLASSES
from delever_vision.detector import crop_normalized_box
from delever_vision.evaluate import _yolo_box_to_xyxy


def _dirty_augmentations(crop: np.ndarray) -> list[tuple[str, np.ndarray]]:
    """8 realistic geometric + lighting variants for fixed-camera dirty table crops."""
    variants: list[tuple[str, np.ndarray]] = [
        ("orig", crop),
        ("fliph", cv2.flip(crop, 1)),
        ("flipv", cv2.flip(crop, 0)),
        ("rot90", cv2.rotate(crop, cv2.ROTATE_90_CLOCKWISE)),
        ("rot180", cv2.rotate(crop, cv2.ROTATE_180)),
        ("rot270", cv2.rotate(crop, cv2.ROTATE_90_COUNTERCLOCKWISE)),
    ]
    bright = np.clip(crop.astype(np.float32) * 1.18 + 8.0, 0, 255).astype(np.uint8)
    dark = np.clip(crop.astype(np.float32) * 0.82 - 6.0, 0, 255).astype(np.uint8)
    variants.append(("bright", bright))
    variants.append(("dark", dark))
    # Slight tighter tabletop crop (emphasizes dishes/trays)
    h, w = crop.shape[:2]
    m = max(1, int(min(h, w) * 0.08))
    if h > 2 * m + 16 and w > 2 * m + 16:
        variants.append(("tight", crop[m : h - m, m : w - m]))
    return variants


def build_table_crops_zip(
    prepared_dir: Path,
    out_zip: Path,
    *,
    context_pad: float = 0.15,
    img_size: int = 224,
) -> dict[str, dict[str, int]]:
    out_zip.parent.mkdir(parents=True, exist_ok=True)
    counts: dict[str, Counter[str]] = {"train": Counter(), "val": Counter()}

    with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for split in ("train", "val"):
            img_dir = prepared_dir / split / "images"
            lbl_dir = prepared_dir / split / "labels"
            for img_p in sorted(img_dir.iterdir()):
                lbl_p = lbl_dir / f"{img_p.stem}.txt"
                if not lbl_p.exists():
                    continue
                frame = cv2.imread(str(img_p))
                if frame is None:
                    continue
                for box_idx, line in enumerate(lbl_p.read_text(encoding="utf-8").splitlines()):
                    parts = line.strip().split()
                    if len(parts) < 5:
                        continue
                    cls_name = UNIFIED_CLASSES[int(parts[0])]
                    gt_box = _yolo_box_to_xyxy(*map(float, parts[1:5]))
                    crop = crop_normalized_box(frame, gt_box, context_pad=context_pad)
                    if crop.size == 0:
                        continue

                    if split == "train" and cls_name == "dirty":
                        items = _dirty_augmentations(crop)
                    elif split == "train" and cls_name == "clear":
                        # Light 2x flip on clear so clear (~1,154) and occupied (~1,530) stay balanced
                        items = [("orig", crop), ("fliph", cv2.flip(crop, 1))]
                    else:
                        items = [("orig", crop)]

                    for tag, variant in items:
                        resized = cv2.resize(
                            variant, (img_size, img_size), interpolation=cv2.INTER_AREA
                        )
                        ok, buf = cv2.imencode(
                            ".jpg", resized, [int(cv2.IMWRITE_JPEG_QUALITY), 92]
                        )
                        if not ok:
                            continue
                        arc = f"{split}/{cls_name}/{img_p.stem}_b{box_idx:02d}_{tag}.jpg"
                        zf.writestr(arc, buf.tobytes())
                        counts[split][cls_name] += 1

    return {sp: dict(c) for sp, c in counts.items()}


def build_oversampled_detector_zip(
    prepared_dir: Path,
    out_zip: Path,
    *,
    dirty_repeat: int = 6,
) -> dict[str, int]:
    out_zip.parent.mkdir(parents=True, exist_ok=True)
    train_lines: list[str] = []
    dirty_imgs = 0
    total_train_imgs = 0
    total_val_imgs = 0

    with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for split in ("train", "val"):
            img_dir = prepared_dir / split / "images"
            lbl_dir = prepared_dir / split / "labels"
            for img_p in sorted(img_dir.iterdir()):
                lbl_p = lbl_dir / f"{img_p.stem}.txt"
                if not lbl_p.exists():
                    continue
                zf.write(img_p, arcname=f"{split}/images/{img_p.name}")
                zf.write(lbl_p, arcname=f"{split}/labels/{lbl_p.name}")

                if split == "train":
                    total_train_imgs += 1
                    has_dirty = any(
                        line.strip().startswith("2 ")
                        for line in lbl_p.read_text(encoding="utf-8").splitlines()
                    )
                    repeats = dirty_repeat if has_dirty else 1
                    if has_dirty:
                        dirty_imgs += 1
                    for _ in range(repeats):
                        train_lines.append(f"./train/images/{img_p.name}")
                else:
                    total_val_imgs += 1

        zf.writestr("train_balanced.txt", "\n".join(train_lines) + "\n")
        data_yaml = (
            "path: .\n"
            "train: train_balanced.txt\n"
            "val: val/images\n"
            "names:\n"
            "  0: occupied\n"
            "  1: clear\n"
            "  2: dirty\n"
        )
        zf.writestr("data.yaml", data_yaml)

    return {
        "unique_train_images": total_train_imgs,
        "dirty_train_images": dirty_imgs,
        "oversampled_train_entries": len(train_lines),
        "val_images": total_val_imgs,
    }


def main() -> None:
    prepared = Path("data/prepared")
    crops_zip = Path("data/colab/table_crops_colab.zip")
    det_zip = Path("data/colab/train_val_v2_oversampled_colab.zip")

    crop_stats = build_table_crops_zip(prepared, crops_zip)
    det_stats = build_oversampled_detector_zip(prepared, det_zip, dirty_repeat=6)

    summary = {
        "table_crops_colab.zip": {
            "size_mb": round(crops_zip.stat().st_size / (1024 * 1024), 2),
            "counts": crop_stats,
        },
        "train_val_v2_oversampled_colab.zip": {
            "size_mb": round(det_zip.stat().st_size / (1024 * 1024), 2),
            "stats": det_stats,
        },
    }
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
