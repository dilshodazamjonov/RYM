r"""Colab L4 v2 training script: trains BOTH models to boost `dirty` recall.

1. Table-crop classifier (`yolo11s-cls.pt` @ 224px) on `table_crops_colab.zip` (~45 s)
2. High-res oversampled table detector (`yolo11s.pt` @ 960px) on `train_val_v2_oversampled_colab.zip` (~3-4 min)

Colab cells:
    # Cell 1 — Install ultralytics & verify L4 GPU
    !pip install -q ultralytics
    !nvidia-smi

    # Cell 2 — Verify uploads finished completely before unzipping
    !ls -lh table_crops_colab.zip train_val_v2_oversampled_colab.zip
    !unzip -q -o table_crops_colab.zip -d /content/table_crops
    !unzip -q -o train_val_v2_oversampled_colab.zip -d /content/delever_v2

    # Cell 3 — Train both models & bundle weights into v2_weights.zip
    !python colab_train_v2.py

    # Cell 4 — Download both trained weights in one zip
    from google.colab import files
    files.download("/content/v2_weights.zip")
"""

from __future__ import annotations

import shutil
import zipfile
from pathlib import Path


def main() -> None:
    from ultralytics import YOLO

    out_bundle = Path("/content/v2_weights.zip")
    saved_weights: list[tuple[str, Path]] = []

    crops_dir = Path("/content/table_crops")
    if crops_dir.exists():
        print("=== [1/2] Training Table-Crop Classifier (yolo11s-cls @ 224) ===")
        cls_model = YOLO("yolo11s-cls.pt")
        cls_res = cls_model.train(
            data=str(crops_dir),
            epochs=40,
            imgsz=224,
            batch=64,
            patience=12,
            project="/content/runs_v2",
            name="table_crop_yolo11s_cls",
            exist_ok=True,
            seed=42,
            hsv_h=0.015,
            hsv_s=0.4,
            hsv_v=0.35,
            fliplr=0.5,
            erasing=0.2,
            workers=4,
        )
        cls_best = Path(cls_res.save_dir) / "weights" / "best.pt"
        if cls_best.exists():
            saved_weights.append(("table_crop_yolo11s_cls.pt", cls_best))

    det_yaml = Path("/content/delever_v2/data.yaml")
    if det_yaml.exists():
        print("=== [2/2] Training Oversampled Detector (yolo11s @ 960) ===")
        det_model = YOLO("yolo11s.pt")
        det_res = det_model.train(
            data=str(det_yaml),
            epochs=60,
            imgsz=960,
            batch=16,
            patience=15,
            project="/content/runs_v2",
            name="table_det_yolo11s_960",
            exist_ok=True,
            seed=42,
            cls=1.0,
            hsv_h=0.015,
            hsv_s=0.5,
            hsv_v=0.4,
            degrees=15.0,
            fliplr=0.5,
            mosaic=0.9,
            copy_paste=0.15,
            close_mosaic=12,
            workers=4,
        )
        det_best = Path(det_res.save_dir) / "weights" / "best.pt"
        if det_best.exists():
            saved_weights.append(("table_det_yolo11s_960.pt", det_best))

    if saved_weights:
        with zipfile.ZipFile(out_bundle, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for arc_name, src_path in saved_weights:
                zf.write(src_path, arcname=arc_name)
                shutil.copy2(src_path, Path("/content") / arc_name)
        print(f"\nBundled {[n for n, _ in saved_weights]} into {out_bundle}")
    else:
        print("No training datasets found under /content/table_crops or /content/delever_v2.")


if __name__ == "__main__":
    main()
