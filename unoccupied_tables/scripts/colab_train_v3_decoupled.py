r"""Colab L4 v3 training script for the 2-stage decoupled binary table classifiers.

Trains in ~90 seconds total on Colab L4:
1. `head1_occ_vs_unocc.pt` — occupied vs unoccupied (wide crop, dirty oversampled inside unoccupied)
2. `head2_clear_vs_dirty.pt` — clear vs dirty (tight tabletop crop, balanced ~1:1)

Colab cells:
    !pip install -q ultralytics
    !unzip -q -o decoupled_v3_colab.zip -d /content/decoupled_v3
    !python colab_train_v3_decoupled.py

    from google.colab import files
    files.download("/content/v3_decoupled_weights.zip")
"""

from __future__ import annotations

import shutil
import zipfile
from pathlib import Path


def main() -> None:
    from ultralytics import YOLO

    root = Path("/content/decoupled_v3")
    saved: list[tuple[str, Path]] = []

    h1_dir = root / "head1_occ_vs_unocc"
    if h1_dir.exists():
        print("=== [1/2] Training Head 1: occupied vs unoccupied (yolo11s-cls @ 224) ===")
        m1 = YOLO("yolo11s-cls.pt")
        r1 = m1.train(
            data=str(h1_dir),
            epochs=35,
            imgsz=224,
            batch=64,
            patience=10,
            project="/content/runs_v3",
            name="head1_occ_vs_unocc",
            exist_ok=True,
            seed=42,
            hsv_h=0.015,
            hsv_s=0.4,
            hsv_v=0.35,
            fliplr=0.5,
            erasing=0.15,
            workers=4,
        )
        p1 = Path(r1.save_dir) / "weights" / "best.pt"
        if p1.exists():
            saved.append(("head1_occ_vs_unocc.pt", p1))

    h2_dir = root / "head2_clear_vs_dirty"
    if h2_dir.exists():
        print("=== [2/2] Training Head 2: clear vs dirty (yolo11s-cls @ 224) ===")
        m2 = YOLO("yolo11s-cls.pt")
        r2 = m2.train(
            data=str(h2_dir),
            epochs=40,
            imgsz=224,
            batch=64,
            patience=12,
            project="/content/runs_v3",
            name="head2_clear_vs_dirty",
            exist_ok=True,
            seed=42,
            hsv_h=0.015,
            hsv_s=0.45,
            hsv_v=0.4,
            fliplr=0.5,
            erasing=0.15,
            workers=4,
        )
        p2 = Path(r2.save_dir) / "weights" / "best.pt"
        if p2.exists():
            saved.append(("head2_clear_vs_dirty.pt", p2))

    bundle = Path("/content/v3_decoupled_weights.zip")
    with zipfile.ZipFile(bundle, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for arc, src in saved:
            zf.write(src, arcname=arc)
            shutil.copy2(src, Path("/content") / arc)
    print(f"\nBundled {[n for n, _ in saved]} into {bundle}")


if __name__ == "__main__":
    main()
