"""Catalog collected public restaurant clips into data/clips/manifest.json and extract keyframes.

Records source URL, author, license, technical metadata (width, height, fps, duration_s),
and split assignment (`dev` vs `eval`, keeping 2-3 clips strictly for evaluation only).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import cv2


def probe_video(path: Path) -> dict[str, Any]:
    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        raise RuntimeError(f"Unable to open video: {path}")
    try:
        width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
        frame_count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        duration_s = round(frame_count / max(fps, 1e-6), 2)
        return {
            "width": width,
            "height": height,
            "fps": round(fps, 3),
            "frame_count": frame_count,
            "duration_s": duration_s,
            "size_mb": round(path.stat().st_size / (1024 * 1024), 2),
        }
    finally:
        cap.release()


def extract_grid_preview(video_path: Path, out_jpg: Path, grid_step: float = 0.1) -> None:
    """Save a middle frame overlaid with a normalized 0.1 coordinate grid for polygon config."""
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        return
    try:
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        cap.set(cv2.CAP_PROP_POS_FRAMES, max(0, total // 3))
        ok, frame = cap.read()
        if not ok or frame is None:
            cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
            ok, frame = cap.read()
        if not ok or frame is None:
            return
        h, w = frame.shape[:2]
        # Draw light normalized coordinate grid for accurate table_outline & seat_zones placement
        for i in range(1, int(round(1.0 / grid_step))):
            val = i * grid_step
            x = int(round(val * w))
            y = int(round(val * h))
            cv2.line(frame, (x, 0), (x, h), (0, 255, 255), 1)
            cv2.line(frame, (0, y), (w, y), (0, 255, 255), 1)
            cv2.putText(
                frame, f"{val:.1f}", (x + 2, 18), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (0, 255, 255), 1
            )
            cv2.putText(
                frame, f"{val:.1f}", (4, y - 4), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (0, 255, 255), 1
            )
        out_jpg.parent.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(out_jpg), frame)
    finally:
        cap.release()


def main() -> None:
    parser = argparse.ArgumentParser(description="Verify clips in manifest.json and extract grid previews.")
    parser.add_argument("--manifest", type=Path, default=Path("data/clips/manifest.json"))
    parser.add_argument("--previews-dir", type=Path, default=Path("data/clips/previews"))
    args = parser.parse_args()

    data = json.loads(args.manifest.read_text(encoding="utf-8"))
    clips = data.get("clips", [])
    eval_count = 0
    dev_count = 0

    for clip in clips:
        vid_path = Path(clip["local_path"])
        meta = probe_video(vid_path)
        clip.update(meta)
        preview_path = args.previews_dir / f"{clip['clip_id']}_grid.jpg"
        extract_grid_preview(vid_path, preview_path)
        clip["preview_grid"] = str(preview_path.as_posix())
        if clip.get("split") == "eval":
            eval_count += 1
        else:
            dev_count += 1

    data["summary"] = {
        "total_clips": len(clips),
        "dev_clips": dev_count,
        "eval_clips": eval_count,
    }
    args.manifest.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(data["summary"], indent=2))


if __name__ == "__main__":
    main()
