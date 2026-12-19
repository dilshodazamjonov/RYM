"""Download, unify, deduplicate, scene-split, and freeze Clean Table v4 + Restaurant FOH V1.

Implements Task 1 strictly:
1. Download Clean Table v4 and Restaurant FOH V1 (via Roboflow API or local exports).
2. Unify table classes to {0: occupied, 1: clear, 2: dirty}.
3. Remove exact and near-duplicates across all splits/datasets using perceptual hashing.
4. Group images by source scene (filename stem + visual background clustering) so no
   scene leaks across train/val/test.
5. Freeze the test split manifest with SHA-256 digests before any model tuning.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import cv2
import imagehash
import numpy as np
import yaml
from PIL import Image

from delever_vision.detector import normalize_table_class_name
from delever_vision.geometry import bbox_area, bbox_intersection_area


UNIFIED_CLASSES = ["occupied", "clear", "dirty"]
UNIFIED_NAME_TO_ID = {name: idx for idx, name in enumerate(UNIFIED_CLASSES)}
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}

ROBOFLOW_DATASETS: dict[str, dict[str, Any]] = {
    "clean_table_v4": {
        "workspace": "rohith-vr9nb",
        "project": "clean-table",
        "version": 4,
        "url": "https://universe.roboflow.com/rohith-vr9nb/clean-table/dataset/4",
        "license": "CC BY 4.0",
    },
    "restaurant_foh_v1": {
        "workspace": "fyp-0xnal",
        "project": "restaurant-foh-v1-knsgk",
        "version": 1,
        "url": "https://universe.roboflow.com/fyp-0xnal/restaurant-foh-v1-knsgk",
        "license": "CC BY 4.0",
    },
}


@dataclass
class ImageRecord:
    dataset: str
    orig_split: str
    image_path: Path
    label_path: Path | None
    sha256: str
    phash: imagehash.ImageHash
    dhash: imagehash.ImageHash
    bg_vector: np.ndarray
    width: int
    height: int
    boxes: list[tuple[int, float, float, float, float]] = field(default_factory=list)
    scene_key: str = ""


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _extract_filename_scene_stem(filename: str) -> str:
    """Strip Roboflow .rf.<hash>, image extensions, and trailing frame numbers."""
    stem = re.sub(r"\.rf\.[0-9a-fA-F]+$", "", Path(filename).stem)
    stem = re.sub(r"_(jpg|jpeg|png|webp)$", "", stem, flags=re.IGNORECASE)
    # Remove trailing frame/counter tokens like _frame_0012, _mp4-0000, -0045, _001, (2)
    stem = re.sub(
        r"([_\-\s]+(frame|img|pic|shot|seq|vid|mp4)?[_\-\s]*\d+|\(\d+\))+$",
        "",
        stem,
        flags=re.IGNORECASE,
    )
    stem = stem.strip("_- ").lower()
    return stem or "unnamed"


def _compute_bg_vector(img_bgr: np.ndarray) -> np.ndarray:
    """Compute a normalized blurred spatial-color descriptor for scene clustering."""
    small = cv2.resize(img_bgr, (16, 16), interpolation=cv2.INTER_AREA)
    hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV).astype(np.float32)
    hsv[:, :, 0] /= 180.0
    hsv[:, :, 1] /= 255.0
    hsv[:, :, 2] /= 255.0
    vec = hsv.reshape(-1)
    norm = float(np.linalg.norm(vec))
    return vec / max(norm, 1e-8)


def download_roboflow_datasets(
    raw_root: Path,
    api_key: str | None = None,
    export_format: str = "yolov8",
) -> dict[str, Path]:
    """Download Clean Table v4 and Restaurant FOH V1 via Roboflow API."""
    key = api_key or os.environ.get("ROBOFLOW_API_KEY")
    if not key:
        raise RuntimeError(
            "ROBOFLOW_API_KEY is not set. Set ROBOFLOW_API_KEY in .env or environment, "
            "or place manual Roboflow YOLO exports under data/raw/clean_table_v4 and "
            "data/raw/restaurant_foh_v1."
        )

    from roboflow import Roboflow

    rf = Roboflow(api_key=key)
    downloaded: dict[str, Path] = {}
    raw_root.mkdir(parents=True, exist_ok=True)

    for name, spec in ROBOFLOW_DATASETS.items():
        target_dir = raw_root / name
        if (target_dir / "data.yaml").exists():
            downloaded[name] = target_dir
            continue
        project = rf.workspace(spec["workspace"]).project(spec["project"])
        version = project.version(spec["version"])
        ds = version.download(export_format, location=str(target_dir))
        downloaded[name] = Path(ds.location)

    return downloaded


def _resolve_raw_boxes_to_unified(
    raw_boxes: list[tuple[str, float, float, float, float]],
    dataset_name: str,
    ignored_classes: Counter[str],
) -> list[tuple[int, float, float, float, float]]:
    """Map raw YOLO boxes to unified {0: occupied, 1: clear, 2: dirty}.

    Handles dual-labeled schemas like Restaurant FOH V1 where outer boxes
    (`occupied_table`, `unoccupied_table`) contain inner tabletop boxes
    (`dirty_table`, `clean_table`) so occupied tables are never double-labeled.
    """
    raw_label_set = {lbl.strip().lower() for lbl, *_ in raw_boxes}
    is_hierarchical = (
        "unoccupied_table" in raw_label_set
        and ("dirty_table" in raw_label_set or "clean_table" in raw_label_set)
    ) or (
        "occupied_table" in raw_label_set
        and ("dirty_table" in raw_label_set or "clean_table" in raw_label_set)
    )

    if not is_hierarchical:
        unified_boxes: list[tuple[int, float, float, float, float]] = []
        for raw_name, cx, cy, bw, bh in raw_boxes:
            unified = normalize_table_class_name(raw_name)
            if unified is None:
                ignored_classes[f"{dataset_name}:{raw_name}"] += 1
                continue
            unified_boxes.append((UNIFIED_NAME_TO_ID[unified], cx, cy, bw, bh))
        return unified_boxes

    # Hierarchical resolution (e.g. Restaurant FOH V1)
    def to_xyxy(cx: float, cy: float, bw: float, bh: float) -> tuple[float, float, float, float]:
        return (cx - bw / 2.0, cy - bh / 2.0, cx + bw / 2.0, cy + bh / 2.0)

    outers: list[tuple[str, float, float, float, float, tuple[float, float, float, float]]] = []
    inners: list[tuple[str, float, float, float, float, tuple[float, float, float, float]]] = []
    for raw_name, cx, cy, bw, bh in raw_boxes:
        key = raw_name.strip().lower()
        xyxy = to_xyxy(cx, cy, bw, bh)
        if key in {"occupied_table", "unoccupied_table"}:
            outers.append((key, cx, cy, bw, bh, xyxy))
        elif key in {"dirty_table", "clean_table"}:
            inners.append((key, cx, cy, bw, bh, xyxy))
        else:
            ignored_classes[f"{dataset_name}:{raw_name}"] += 1

    matched_inners: set[int] = set()
    resolved: list[tuple[int, float, float, float, float]] = []

    for o_key, cx, cy, bw, bh, o_xyxy in outers:
        nested_dirty = False
        for idx, (i_key, _, _, _, _, i_xyxy) in enumerate(inners):
            inter = bbox_intersection_area(o_xyxy, i_xyxy)
            min_area = max(1e-6, min(bbox_area(o_xyxy), bbox_area(i_xyxy)))
            if inter / min_area >= 0.35:
                matched_inners.add(idx)
                if i_key == "dirty_table":
                    nested_dirty = True

        if o_key == "occupied_table":
            resolved.append((UNIFIED_NAME_TO_ID["occupied"], cx, cy, bw, bh))
        else:
            # unoccupied_table: dirty if nested dirty_table is present, else clear
            cid = UNIFIED_NAME_TO_ID["dirty"] if nested_dirty else UNIFIED_NAME_TO_ID["clear"]
            resolved.append((cid, cx, cy, bw, bh))

    # Any standalone clean_table/dirty_table not nested inside an outer box
    for idx, (i_key, cx, cy, bw, bh, _) in enumerate(inners):
        if idx in matched_inners:
            continue
        cid = UNIFIED_NAME_TO_ID["dirty"] if i_key == "dirty_table" else UNIFIED_NAME_TO_ID["clear"]
        resolved.append((cid, cx, cy, bw, bh))

    return resolved


def _load_dataset_records(dataset_name: str, dataset_dir: Path) -> tuple[list[ImageRecord], Counter[str]]:
    """Load all images and remap table-state YOLO annotations to unified class IDs."""
    yaml_path = dataset_dir / "data.yaml"
    if not yaml_path.exists():
        raise FileNotFoundError(f"Missing data.yaml in {dataset_dir}")

    meta = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
    raw_names = meta.get("names", [])
    if isinstance(raw_names, dict):
        id_to_raw = {int(k): str(v) for k, v in raw_names.items()}
    else:
        id_to_raw = {idx: str(v) for idx, v in enumerate(raw_names)}

    ignored_classes: Counter[str] = Counter()
    records: list[ImageRecord] = []

    for split_name in ("train", "valid", "val", "test"):
        img_dir = dataset_dir / split_name / "images"
        lbl_dir = dataset_dir / split_name / "labels"
        if not img_dir.exists():
            continue

        for img_path in sorted(img_dir.iterdir()):
            if img_path.suffix.lower() not in IMAGE_EXTS:
                continue
            lbl_path = lbl_dir / f"{img_path.stem}.txt"
            raw_boxes: list[tuple[str, float, float, float, float]] = []
            if lbl_path.exists():
                for line in lbl_path.read_text(encoding="utf-8").splitlines():
                    parts = line.strip().split()
                    if len(parts) < 5:
                        continue
                    raw_id = int(float(parts[0]))
                    raw_name = id_to_raw.get(raw_id, str(raw_id))
                    cx, cy, bw, bh = (float(parts[1]), float(parts[2]), float(parts[3]), float(parts[4]))
                    raw_boxes.append((raw_name, cx, cy, bw, bh))

            boxes = _resolve_raw_boxes_to_unified(raw_boxes, dataset_name, ignored_classes)

            img_bgr = cv2.imread(str(img_path))
            if img_bgr is None:
                continue
            h, w = img_bgr.shape[:2]
            pil_img = Image.fromarray(cv2.cvtColor(img_bgr, cv2.COLOR_BGR2RGB))
            records.append(
                ImageRecord(
                    dataset=dataset_name,
                    orig_split=split_name,
                    image_path=img_path,
                    label_path=lbl_path if lbl_path.exists() else None,
                    sha256=_file_sha256(img_path),
                    phash=imagehash.phash(pil_img),
                    dhash=imagehash.dhash(pil_img),
                    bg_vector=_compute_bg_vector(img_bgr),
                    width=w,
                    height=h,
                    boxes=boxes,
                )
            )
    return records, ignored_classes


def remove_near_duplicates(
    records: list[ImageRecord],
    phash_max_dist: int = 2,
    combo_phash_dist: int = 4,
    combo_dhash_dist: int = 2,
) -> tuple[list[ImageRecord], list[dict[str, Any]]]:
    """Remove exact and near-duplicate images across all datasets and splits.

    On fixed CCTV cameras, static backgrounds dominate full-frame perceptual hashes,
    so non-exact near-duplicates are only dropped if both hashes are very close and
    their table class composition is identical (preserving rare dirty-state frames).
    """
    # Prefer images with more table boxes, then higher resolution, then deterministic sha256
    ordered = sorted(
        records,
        key=lambda r: (-len(r.boxes), -(r.width * r.height), r.sha256),
    )

    kept: list[ImageRecord] = []
    kept_cls_sigs: list[tuple[tuple[int, int], ...]] = []
    dropped: list[dict[str, Any]] = []
    seen_sha: dict[str, ImageRecord] = {}

    for rec in ordered:
        cls_sig = tuple(sorted(Counter(b[0] for b in rec.boxes).items()))
        if rec.sha256 in seen_sha:
            canon = seen_sha[rec.sha256]
            dropped.append(
                {
                    "dropped": str(rec.image_path),
                    "kept": str(canon.image_path),
                    "reason": "exact_sha256",
                    "phash_dist": 0,
                    "dhash_dist": 0,
                }
            )
            continue

        matched_canon: ImageRecord | None = None
        matched_p = 999
        matched_d = 999
        for canon, canon_sig in zip(kept, kept_cls_sigs):
            p_dist = int(rec.phash - canon.phash)
            if p_dist > combo_phash_dist:
                continue
            d_dist = int(rec.dhash - canon.dhash)
            # Identical hash (0, 0) is always a duplicate; near-dups require matching class counts
            if p_dist == 0 and d_dist == 0:
                matched_canon = canon
                matched_p = p_dist
                matched_d = d_dist
                break
            if cls_sig != canon_sig:
                continue
            if p_dist <= phash_max_dist and d_dist <= 4:
                matched_canon = canon
                matched_p = p_dist
                matched_d = d_dist
                break
            if p_dist <= combo_phash_dist and d_dist <= combo_dhash_dist:
                matched_canon = canon
                matched_p = p_dist
                matched_d = d_dist
                break

        if matched_canon is not None:
            dropped.append(
                {
                    "dropped": str(rec.image_path),
                    "kept": str(matched_canon.image_path),
                    "reason": "near_duplicate_hash",
                    "phash_dist": matched_p,
                    "dhash_dist": matched_d,
                }
            )
        else:
            kept.append(rec)
            kept_cls_sigs.append(cls_sig)
            seen_sha[rec.sha256] = rec

    return kept, dropped


def assign_source_scenes(
    records: list[ImageRecord],
    bg_cosine_threshold: float = 0.965,
    scene_phash_threshold: int = 14,
) -> dict[str, list[ImageRecord]]:
    """Group images by source scene using filename stems + visual background clustering."""
    n = len(records)
    parent = list(range(n))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(i: int, j: int) -> None:
        ri, rj = find(i), find(j)
        if ri != rj:
            parent[rj] = ri

    # 1. Group identical non-generic filename stems within each dataset
    stem_buckets: dict[tuple[str, str], list[int]] = defaultdict(list)
    generic_stems = {"unnamed", "image", "img", "frame", "photo", "capture", "screenshot"}
    for idx, rec in enumerate(records):
        stem = _extract_filename_scene_stem(rec.image_path.name)
        if stem not in generic_stems and len(stem) >= 4:
            stem_buckets[(rec.dataset, stem)].append(idx)

    for idxs in stem_buckets.values():
        first = idxs[0]
        for other in idxs[1:]:
            union(first, other)

    # 2. Merge visually identical camera backgrounds (fixed-camera frames with different names)
    by_dataset: dict[str, list[int]] = defaultdict(list)
    for idx, rec in enumerate(records):
        by_dataset[rec.dataset].append(idx)

    for ds_idxs in by_dataset.values():
        if len(ds_idxs) < 2:
            continue
        vecs = np.stack([records[i].bg_vector for i in ds_idxs], axis=0)
        sim = vecs @ vecs.T
        m = len(ds_idxs)
        for a in range(m):
            ia = ds_idxs[a]
            for b in range(a + 1, m):
                if sim[a, b] >= bg_cosine_threshold:
                    ib = ds_idxs[b]
                    if int(records[ia].phash - records[ib].phash) <= scene_phash_threshold:
                        union(ia, ib)

    groups_by_root: dict[int, list[ImageRecord]] = defaultdict(list)
    for idx, rec in enumerate(records):
        groups_by_root[find(idx)].append(rec)

    scenes: dict[str, list[ImageRecord]] = {}
    for root_idx, items in sorted(groups_by_root.items(), key=lambda kv: kv[1][0].sha256):
        ds = items[0].dataset
        stem = _extract_filename_scene_stem(items[0].image_path.name)
        scene_id = f"{ds}__{stem}__{items[0].sha256[:6]}"
        for rec in items:
            rec.scene_key = scene_id
        scenes[scene_id] = items
    return scenes


def split_scenes_stratified(
    scenes: dict[str, list[ImageRecord]],
    train_ratio: float = 0.68,
    val_ratio: float = 0.16,
    test_ratio: float = 0.16,
) -> dict[str, list[ImageRecord]]:
    """Assign whole scene groups to train/val/test without scene leakage.

    Splits independently per source dataset so every dataset contributes unseen
    source scenes to train, val, and the frozen test split with balanced classes.
    """
    ratios = {"train": train_ratio, "val": val_ratio, "test": test_ratio}
    split_records: dict[str, list[ImageRecord]] = {"train": [], "val": [], "test": []}

    scenes_by_dataset: dict[str, list[tuple[str, list[ImageRecord]]]] = defaultdict(list)
    for sid, items in scenes.items():
        scenes_by_dataset[items[0].dataset].append((sid, items))

    for _, ds_scenes in sorted(scenes_by_dataset.items()):
        total_images = max(1, sum(len(v) for _, v in ds_scenes))
        split_counts: dict[str, int] = {"train": 0, "val": 0, "test": 0}
        split_class_counts: dict[str, Counter[int]] = {
            "train": Counter(),
            "val": Counter(),
            "test": Counter(),
        }

        total_class_counts: Counter[int] = Counter()
        for _, items in ds_scenes:
            for rec in items:
                for box in rec.boxes:
                    total_class_counts[box[0]] += 1

        # Deterministic largest-first order within this dataset
        ordered_scenes = sorted(ds_scenes, key=lambda kv: (-len(kv[1]), kv[0]))

        for _, items in ordered_scenes:
            scene_cls = Counter(box[0] for rec in items for box in rec.boxes)
            best_split = "train"
            best_priority = float("-inf")
            for sp in ("train", "val", "test"):
                cur_img_share = split_counts[sp] / total_images
                img_deficit = (ratios[sp] - cur_img_share) / max(ratios[sp], 1e-6)
                cls_bonus = 0.0
                for cid, total_c in total_class_counts.items():
                    if total_c == 0 or scene_cls[cid] == 0:
                        continue
                    cur_c_share = split_class_counts[sp][cid] / total_c
                    cls_deficit = (ratios[sp] - cur_c_share) / max(ratios[sp], 1e-6)
                    missing_boost = 0.35 if split_class_counts[sp][cid] == 0 else 0.0
                    cls_bonus += 0.25 * cls_deficit + missing_boost

                priority = img_deficit * 2.0 + cls_bonus
                if priority > best_priority:
                    best_priority = priority
                    best_split = sp

            split_records[best_split].extend(items)
            split_counts[best_split] += len(items)
            split_class_counts[best_split].update(scene_cls)

    return split_records


def prepare_and_freeze_datasets(
    dataset_dirs: dict[str, Path],
    output_dir: Path,
    *,
    drop_unlabeled_images: bool = True,
    phash_max_dist: int = 4,
    force_unfreeze: bool = False,
) -> dict[str, Any]:
    """Run full deduplication, scene-grouped splitting, and frozen test manifest export."""
    manifest_path = output_dir / "frozen_test_manifest.json"
    if manifest_path.exists() and not force_unfreeze:
        raise RuntimeError(
            f"Frozen test split already exists at {manifest_path}. "
            "Do not re-split after tuning unless --force-unfreeze is passed explicitly."
        )

    all_records: list[ImageRecord] = []
    ignored_classes: Counter[str] = Counter()
    raw_counts_by_dataset: dict[str, int] = {}

    for ds_name, ds_dir in dataset_dirs.items():
        recs, ignored = _load_dataset_records(ds_name, ds_dir)
        raw_counts_by_dataset[ds_name] = len(recs)
        all_records.extend(recs)
        ignored_classes.update(ignored)

    if drop_unlabeled_images:
        labeled_records = [r for r in all_records if len(r.boxes) > 0]
        dropped_empty = len(all_records) - len(labeled_records)
    else:
        labeled_records = all_records
        dropped_empty = 0

    deduped, dropped_dups = remove_near_duplicates(
        labeled_records, phash_max_dist=phash_max_dist
    )
    scenes = assign_source_scenes(deduped)
    splits = split_scenes_stratified(scenes)

    # Write unified YOLO dataset layout
    if output_dir.exists():
        for sp in ("train", "val", "test"):
            sp_dir = output_dir / sp
            if sp_dir.exists():
                shutil.rmtree(sp_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    split_summary: dict[str, Any] = {}
    frozen_test_entries: list[dict[str, Any]] = []

    for sp_name, recs in splits.items():
        img_out_dir = output_dir / sp_name / "images"
        lbl_out_dir = output_dir / sp_name / "labels"
        img_out_dir.mkdir(parents=True, exist_ok=True)
        lbl_out_dir.mkdir(parents=True, exist_ok=True)

        cls_counter: Counter[str] = Counter()
        scene_ids: set[str] = set()
        for rec in recs:
            scene_ids.add(rec.scene_key)
            out_stem = f"{rec.dataset}_{rec.sha256[:12]}"
            out_img = img_out_dir / f"{out_stem}{rec.image_path.suffix.lower()}"
            out_lbl = lbl_out_dir / f"{out_stem}.txt"
            shutil.copy2(rec.image_path, out_img)

            lbl_lines = [
                f"{cid} {cx:.6f} {cy:.6f} {bw:.6f} {bh:.6f}"
                for (cid, cx, cy, bw, bh) in rec.boxes
            ]
            out_lbl.write_text("\n".join(lbl_lines) + ("\n" if lbl_lines else ""), encoding="utf-8")

            for cid, *_ in rec.boxes:
                cls_counter[UNIFIED_CLASSES[cid]] += 1

            if sp_name == "test":
                frozen_test_entries.append(
                    {
                        "image": f"test/images/{out_img.name}",
                        "label": f"test/labels/{out_lbl.name}",
                        "dataset": rec.dataset,
                        "scene_key": rec.scene_key,
                        "image_sha256": rec.sha256,
                        "label_sha256": _file_sha256(out_lbl),
                        "box_count": len(rec.boxes),
                    }
                )

        split_summary[sp_name] = {
            "images": len(recs),
            "scenes": len(scene_ids),
            "boxes_by_class": dict(cls_counter),
        }

    # Verify zero scene overlap across splits
    train_scenes = {r.scene_key for r in splits["train"]}
    val_scenes = {r.scene_key for r in splits["val"]}
    test_scenes = {r.scene_key for r in splits["test"]}
    assert train_scenes.isdisjoint(val_scenes)
    assert train_scenes.isdisjoint(test_scenes)
    assert val_scenes.isdisjoint(test_scenes)

    data_yaml = {
        "path": ".",
        "train": "train/images",
        "val": "val/images",
        "test": "test/images",
        "names": {idx: name for idx, name in enumerate(UNIFIED_CLASSES)},
    }
    (output_dir / "data.yaml").write_text(
        yaml.safe_dump(data_yaml, sort_keys=False), encoding="utf-8"
    )

    frozen_manifest = {
        "frozen": True,
        "unified_classes": UNIFIED_CLASSES,
        "test_scene_count": len(test_scenes),
        "test_image_count": len(frozen_test_entries),
        "entries": sorted(frozen_test_entries, key=lambda e: e["image"]),
    }
    manifest_path.write_text(json.dumps(frozen_manifest, indent=2) + "\n", encoding="utf-8")

    report = {
        "raw_counts_by_dataset": raw_counts_by_dataset,
        "dropped_without_table_boxes": dropped_empty,
        "near_duplicates_removed": len(dropped_dups),
        "total_unique_images": len(deduped),
        "total_source_scenes": len(scenes),
        "ignored_non_table_classes": dict(ignored_classes),
        "splits": split_summary,
        "frozen_test_manifest": str(manifest_path.as_posix()),
    }
    (output_dir / "dataset_audit.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )
    (output_dir / "dedup_report.json").write_text(
        json.dumps(dropped_dups, indent=2) + "\n", encoding="utf-8"
    )
    return report


def verify_frozen_test_manifest(prepared_dir: Path) -> bool:
    """Confirm every frozen test image and label still matches its original SHA-256."""
    manifest_path = prepared_dir / "frozen_test_manifest.json"
    if not manifest_path.exists():
        raise FileNotFoundError(f"Missing frozen test manifest: {manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    for entry in manifest["entries"]:
        img_p = prepared_dir / entry["image"]
        lbl_p = prepared_dir / entry["label"]
        if not img_p.exists() or not lbl_p.exists():
            raise RuntimeError(f"Frozen test file missing: {entry['image']}")
        if _file_sha256(img_p) != entry["image_sha256"]:
            raise RuntimeError(f"Frozen test image modified: {entry['image']}")
        if _file_sha256(lbl_p) != entry["label_sha256"]:
            raise RuntimeError(f"Frozen test label modified: {entry['label']}")
    return True
