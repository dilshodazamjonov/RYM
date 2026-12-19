r"""Google Colab L4 training script for Delever Vision baseline table-state model.

Trains YOLO11n strictly on `train/` and `val/` from `train_val_colab.zip`
(the frozen `test/` split is intentionally excluded from the Colab archive).

Colab quick-start cells:
    # Cell 1 — Install ultralytics & verify L4 GPU
    !pip install -q ultralytics
    !nvidia-smi

    # Cell 2 — Upload train_val_colab.zip (or copy from Google Drive) and unzip
    !unzip -q train_val_colab.zip -d /content/delever_dataset

    # Cell 3 — Train baseline YOLO11n on L4 GPU (~2-3 minutes)
    !python colab_train_yolo11.py --data /content/delever_dataset/data.yaml --model yolo11n.pt --epochs 60

    # Cell 4 — Download best weights back to local machine:
    # from google.colab import files
    # files.download("runs/delever_table/yolo11n_baseline/weights/best.pt")

Then locally (inside `unoccupied_tables/`), place `best.pt` at
`data/models/clean_table_yolo11n.pt` and run the head-to-head comparison:
    $env:PYTHONPATH="src"
    ..\.venv\Scripts\python.exe scripts\run_baselines.py `
        --coco-weights data\models\yolo11n.pt `
        --clean-table-weights data\models\clean_table_yolo11n.pt
"""

from __future__ import annotations

import argparse
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(description="Train YOLO11 table-state baseline on Colab L4.")
    parser.add_argument("--data", type=Path, required=True, help="Path to data.yaml (train/val only)")
    parser.add_argument("--model", type=str, default="yolo11n.pt", help="Base YOLO11 weights (yolo11n.pt or yolo11s.pt)")
    parser.add_argument("--epochs", type=int, default=60, help="Training epochs")
    parser.add_argument("--imgsz", type=int, default=640, help="Input image size")
    parser.add_argument("--batch", type=int, default=32, help="Batch size (32 fits easily on Colab L4 24GB)")
    parser.add_argument("--patience", type=int, default=15, help="Early stopping patience")
    parser.add_argument("--name", type=str, default="yolo11n_baseline", help="Run name")
    args = parser.parse_args()

    from ultralytics import YOLO

    model = YOLO(args.model)
    model.train(
        data=str(args.data),
        epochs=args.epochs,
        imgsz=args.imgsz,
        batch=args.batch,
        patience=args.patience,
        project="runs/delever_table",
        name=args.name,
        exist_ok=True,
        seed=42,
        # Mild lighting/scale/flip augmentations suitable for fixed dining-room CCTV
        hsv_h=0.015,
        hsv_s=0.5,
        hsv_v=0.4,
        fliplr=0.5,
        mosaic=0.8,
        close_mosaic=10,
        workers=4,
    )


if __name__ == "__main__":
    main()
