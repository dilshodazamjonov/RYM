r"""Colab L4 v4 training script for 3-class `table_crop_yolo11s_cls_v4.pt` (~45 s on L4).

Colab cell:
    !pip install -q ultralytics
    !unzip -q -o /content/drive/MyDrive/table_crops_v4_colab.zip -d /content/table_crops_v4
    !python /content/drive/MyDrive/colab_train_v4_crops.py
    !cp /content/table_crop_yolo11s_cls_v4.pt /content/drive/MyDrive/table_crop_yolo11s_cls_v4.pt

    from google.colab import files
    files.download("/content/table_crop_yolo11s_cls_v4.pt")
"""

from __future__ import annotations

import shutil
from pathlib import Path


def main() -> None:
    from ultralytics import YOLO

    model = YOLO("yolo11s-cls.pt")
    res = model.train(
        data="/content/table_crops_v4",
        epochs=40,
        imgsz=224,
        batch=64,
        patience=12,
        project="/content/runs_v4",
        name="table_crop_yolo11s_cls_v4",
        exist_ok=True,
        seed=42,
        hsv_h=0.015,
        hsv_s=0.45,
        hsv_v=0.4,
        fliplr=0.5,
        erasing=0.15,
        workers=4,
    )
    best = Path(res.save_dir) / "weights" / "best.pt"
    out = Path("/content/table_crop_yolo11s_cls_v4.pt")
    shutil.copy2(best, out)
    print(f"Saved v4 weights to {out}")


if __name__ == "__main__":
    main()
