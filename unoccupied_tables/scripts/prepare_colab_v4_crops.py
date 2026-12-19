r"""Build Colab L4 v4 table-crop training bundle with verified multi-restaurant `dirty` tables.

Strictly uses:
- `data/prepared/train` (`occupied`, `clear`, `dirty` — filtering <60px blurry dirty blobs)
- High-purity (`p_unocc >= 0.72`) person-free `photo*` dirty tables from `dirty_table_v1`
  (strictly excluding `cam1_1hour` [val] and `cam2_1hour` [frozen test] -> zero leakage!)
- Untouched `data/prepared/val` for model selection.
The frozen `data/prepared/test` split is NEVER read or included.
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


def _dirty_variants_6x(crop: np.ndarray) -> list[tuple[str, np.ndarray]]:
    """6 clean geometric + lighting variants."""
    bright = np.clip(crop.astype(np.float32) * 1.15 + 8.0, 0, 255).astype(np.uint8)
    dark = np.clip(crop.astype(np.float32) * 0.85 - 6.0, 0, 255).astype(np.uint8)
    return [
        ("orig", crop),
        ("fliph", cv2.flip(crop, 1)),
        ("rot90", cv2.rotate(crop, cv2.ROTATE_90_CLOCKWISE)),
        ("rot180", cv2.rotate(crop, cv2.ROTATE_180)),
        ("bright", bright),
        ("dark", dark),
    ]


def _write_jpg(zf: zipfile.ZipFile, arcname: str, img: np.ndarray, size: int = 224) -> bool:
    resized = cv2.resize(img, (size, size), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", resized, [int(cv2.IMWRITE_JPEG_QUALITY), 92])
    if not ok:
        return False
    zf.writestr(arcname, buf.tobytes())
    return True


def main() -> None:
    prepared = Path("data/prepared")
    pure_json = Path("data/colab/pure_dirty_photo_boxes.json")
    out_zip = Path("data/colab/table_crops_v4_colab.zip")
    out_zip.parent.mkdir(parents=True, exist_ok=True)

    counts: dict[str, Counter[str]] = {"train": Counter(), "val": Counter()}
    added_extra_dirty = 0

    with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        # 1. Existing train & val crops from data/prepared (frozen test untouched)
        for split in ("train", "val"):
            img_dir = prepared / split / "images"
            lbl_dir = prepared / split / "labels"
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
                    if split == "train" and cls_name == "dirty" and min(bw * fw, bh * fh) < 60:
                        continue
                    gt_box = _yolo_box_to_xyxy(cx, cy, bw, bh)
                    crop = crop_normalized_box(frame, gt_box, context_pad=0.15)
                    if crop.size == 0:
                        continue

                    if split == "train" and cls_name == "dirty":
                        items = _dirty_variants_6x(crop)
                    elif split == "train" and cls_name == "clear":
                        items = [("orig", crop), ("fliph", cv2.flip(crop, 1))]
                    else:
                        items = [("orig", crop)]

                    for tag, variant in items:
                        arc = f"{split}/{cls_name}/{img_p.stem}_b{box_idx:02d}_{tag}.jpg"
                        if _write_jpg(zf, arc, variant):
                            counts[split][cls_name] += 1

        # 2. Verified person-free multi-restaurant dirty tables from dirty_table_v1 (photo* only!)
        if pure_json.exists():
            pure_items = [
                x for x in json.loads(pure_json.read_text(encoding="utf-8"))
                if x.get("p_unocc", 0.0) >= 0.72 and Path(x["image_path"]).name.startswith("photo")
            ]
            img_cache: dict[str, np.ndarray | None] = {}
            for idx, item in enumerate(pure_items):
                ip = item["image_path"]
                if ip not in img_cache:
                    if len(img_cache) > 4:
                        img_cache.clear()
                    img_cache[ip] = cv2.imread(ip)
                frame = img_cache[ip]
                if frame is None:
                    continue
                gt_box = _yolo_box_to_xyxy(item["cx"], item["cy"], item["bw"], item["bh"])
                crop = crop_normalized_box(frame, gt_box, context_pad=0.15)
                if crop.size == 0:
                    continue
                added_extra_dirty += 1
                for tag, variant in _dirty_variants_6x(crop):
                    arc = f"train/dirty/dirtyv1_{idx:04d}_{tag}.jpg"
                    if _write_jpg(zf, arc, variant):
                        counts["train"]["dirty"] += 1

    summary = {
        "zip_path": str(out_zip.as_posix()),
        "size_mb": round(out_zip.stat().st_size / (1024 * 1024), 2),
        "added_verified_photo_dirty_tables": added_extra_dirty,
        "counts": {sp: dict(c) for sp, c in counts.items()},
    }
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
