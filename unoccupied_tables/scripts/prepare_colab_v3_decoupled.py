r"""Build Colab L4 v3 decoupled 2-head binary training bundle.

Strictly reads `data/prepared/train` and `data/prepared/val` ONLY.
The frozen `data/prepared/test` split is NEVER touched.

Output: `data/colab/decoupled_v3_colab.zip` containing:
1. `head1_occ_vs_unocc/{train,val}/{occupied,unoccupied}`
   - Wide crop (`context_pad=0.15`) capturing seated people around the table.
   - Oversamples sharp `dirty` crops inside `train/unoccupied` so ~50% of
     unoccupied examples have dishes/trays — preventing Head 1 from cheating on clutter.
2. `head2_clear_vs_dirty/{train,val}/{clear,dirty}`
   - Tight tabletop crop (`context_pad=-0.05`) trimming out neighboring legs/chairs.
   - Filters tiny `<60px` blurry `dirty` blobs in `train/` and balances `clear` vs `dirty` ~1:1.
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


def _rich_dirty_variants(crop: np.ndarray) -> list[tuple[str, np.ndarray]]:
    """12 realistic geometric + lighting variants for sharp dirty tabletop crops."""
    variants: list[tuple[str, np.ndarray]] = [
        ("orig", crop),
        ("fliph", cv2.flip(crop, 1)),
        ("flipv", cv2.flip(crop, 0)),
        ("rot90", cv2.rotate(crop, cv2.ROTATE_90_CLOCKWISE)),
        ("rot180", cv2.rotate(crop, cv2.ROTATE_180)),
        ("rot270", cv2.rotate(crop, cv2.ROTATE_90_COUNTERCLOCKWISE)),
        ("rot90_fliph", cv2.flip(cv2.rotate(crop, cv2.ROTATE_90_CLOCKWISE), 1)),
        ("rot270_fliph", cv2.flip(cv2.rotate(crop, cv2.ROTATE_90_COUNTERCLOCKWISE), 1)),
    ]
    bright = np.clip(crop.astype(np.float32) * 1.18 + 10.0, 0, 255).astype(np.uint8)
    dark = np.clip(crop.astype(np.float32) * 0.80 - 8.0, 0, 255).astype(np.uint8)
    variants.append(("bright", bright))
    variants.append(("dark", dark))

    h, w = crop.shape[:2]
    m = max(1, int(min(h, w) * 0.08))
    if h > 2 * m + 16 and w > 2 * m + 16:
        inner = crop[m : h - m, m : w - m]
        variants.append(("tight", inner))
        variants.append(("tight_fliph", cv2.flip(inner, 1)))
    return variants


def _write_jpg(zf: zipfile.ZipFile, arcname: str, img: np.ndarray, size: int = 224) -> bool:
    resized = cv2.resize(img, (size, size), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", resized, [int(cv2.IMWRITE_JPEG_QUALITY), 92])
    if not ok:
        return False
    zf.writestr(arcname, buf.tobytes())
    return True


def build_decoupled_v3_zip(
    prepared_dir: Path,
    out_zip: Path,
    *,
    min_dirty_px: int = 60,
    occ_context_pad: float = 0.15,
    dirty_context_pad: float = -0.05,
    img_size: int = 224,
) -> dict[str, object]:
    out_zip.parent.mkdir(parents=True, exist_ok=True)
    h1_counts: dict[str, Counter[str]] = {"train": Counter(), "val": Counter()}
    h2_counts: dict[str, Counter[str]] = {"train": Counter(), "val": Counter()}
    filtered_small_dirty = 0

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
                fh, fw = frame.shape[:2]

                for box_idx, line in enumerate(lbl_p.read_text(encoding="utf-8").splitlines()):
                    parts = line.strip().split()
                    if len(parts) < 5:
                        continue
                    cls_name = UNIFIED_CLASSES[int(parts[0])]
                    cx, cy, bw, bh = map(float, parts[1:5])
                    min_side_px = min(bw * fw, bh * fh)
                    gt_box = _yolo_box_to_xyxy(cx, cy, bw, bh)

                    wide_crop = crop_normalized_box(frame, gt_box, context_pad=occ_context_pad)
                    tight_crop = crop_normalized_box(frame, gt_box, context_pad=dirty_context_pad)
                    if wide_crop.size == 0 or tight_crop.size == 0:
                        continue

                    # --- Head 1: occupied vs unoccupied ---
                    h1_label = "occupied" if cls_name == "occupied" else "unoccupied"
                    if split == "train" and cls_name == "dirty":
                        if min_side_px < min_dirty_px:
                            filtered_small_dirty += 1
                            continue
                        h1_items = _rich_dirty_variants(wide_crop)
                    else:
                        h1_items = [("orig", wide_crop)]

                    for tag, variant in h1_items:
                        arc = f"head1_occ_vs_unocc/{split}/{h1_label}/{img_p.stem}_b{box_idx:02d}_{cls_name}_{tag}.jpg"
                        if _write_jpg(zf, arc, variant, size=img_size):
                            h1_counts[split][h1_label] += 1

                    # --- Head 2: clear vs dirty (unoccupied tables only) ---
                    if cls_name in {"clear", "dirty"}:
                        if split == "train" and cls_name == "dirty":
                            h2_items = _rich_dirty_variants(tight_crop)
                        else:
                            h2_items = [("orig", tight_crop)]
                        for tag, variant in h2_items:
                            arc = f"head2_clear_vs_dirty/{split}/{cls_name}/{img_p.stem}_b{box_idx:02d}_{tag}.jpg"
                            if _write_jpg(zf, arc, variant, size=img_size):
                                h2_counts[split][cls_name] += 1

    return {
        "zip_path": str(out_zip.as_posix()),
        "size_mb": round(out_zip.stat().st_size / (1024 * 1024), 2),
        "filtered_tiny_train_dirty_boxes": filtered_small_dirty,
        "head1_occ_vs_unocc": {sp: dict(c) for sp, c in h1_counts.items()},
        "head2_clear_vs_dirty": {sp: dict(c) for sp, c in h2_counts.items()},
    }


def main() -> None:
    summary = build_decoupled_v3_zip(
        prepared_dir=Path("data/prepared"),
        out_zip=Path("data/colab/decoupled_v3_colab.zip"),
    )
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
