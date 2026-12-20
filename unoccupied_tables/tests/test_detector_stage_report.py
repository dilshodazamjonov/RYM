"""The producer states which detection stages actually ran (Stage 8C).

`cctv_live` is documented as "COCO-960 people + clean-reference diff + YOLO-World
tableware", but when the tableware weights file is missing the stage is skipped and,
before 8C, nothing said so: Stage 8A/8B runs on G421 were made without it. These tests
pin the report (summary JSON `stages`) and the stderr warning that make a missing stage
visible. Events, manifest, timing and event ids are not involved.

Detectors are built with `__new__` (no weights are loaded); the CLI tests replace only
the model loader and the video loop, which need weights and a recording.
"""

from __future__ import annotations

import json
import runpy
import sys
import types
from pathlib import Path
from typing import Any

import pytest

from delever_vision.detector import (
    CocoYoloTableDetector,
    HybridCctvTableDetector,
    TableCropClassifierDetector,
    describe_detector_stages,
)
from delever_vision.live_process import LiveProcessResult
from delever_vision.pipeline import PipelineStats

TW_DEFAULT = "data/models/yolov8s-worldv2-tableware.pt"
LOADED_MODEL: Any = object()  # what a detector holds once a tableware model is loaded


def _coco(name: str, tableware_model: Any) -> CocoYoloTableDetector:
    det = CocoYoloTableDetector.__new__(CocoYoloTableDetector)
    det.name = name
    det._tableware_model = tableware_model
    return det


def test_cctv_live_without_tableware_model_is_reported_and_warned() -> None:
    report = describe_detector_stages("cctv_live", _coco("coco_yolo11n", None), tableware_weights=TW_DEFAULT)

    assert report["backend"] == "cctv_live"
    assert report["detector"] == "coco_yolo11n"
    assert report["tableware_model"] == {"part_of_backend": True, "loaded": False, "path": TW_DEFAULT}
    assert len(report["warnings"]) == 1
    assert TW_DEFAULT in report["warnings"][0]


def test_loaded_tableware_model_is_reported_from_the_detector_not_the_file() -> None:
    # The path does not exist on purpose: "loaded" must describe the detector, not a file check.
    report = describe_detector_stages(
        "cctv_live", _coco("cctv_live_yolo11n", LOADED_MODEL), tableware_weights="no/such/file.pt"
    )

    assert report["tableware_model"] == {"part_of_backend": True, "loaded": True, "path": "no/such/file.pt"}
    assert report["warnings"] == []


def test_hybrid_cctv_fallback_to_the_crop_classifier_is_warned() -> None:
    det = TableCropClassifierDetector.__new__(TableCropClassifierDetector)
    det.name = "crop_cls_table_crop_yolo11s_cls"

    report = describe_detector_stages("hybrid_cctv", det, tableware_weights="tw.pt")

    assert report["tableware_model"] == {"part_of_backend": True, "loaded": False, "path": "tw.pt"}
    assert len(report["warnings"]) == 1
    assert "crop_cls_table_crop_yolo11s_cls" in report["warnings"][0]
    assert "tw.pt" in report["warnings"][0]


def test_full_hybrid_cctv_detector_is_not_warned() -> None:
    det = HybridCctvTableDetector.__new__(HybridCctvTableDetector)
    det.name = "hybrid_table_crop_yolo11s_cls"
    det._tableware_model = LOADED_MODEL

    report = describe_detector_stages("hybrid_cctv", det, tableware_weights="tw.pt")

    assert report["tableware_model"]["loaded"] is True
    assert report["warnings"] == []


@pytest.mark.parametrize("backend", ["coco", "crop_cls", "clean_table"])
def test_backends_without_a_tableware_stage_are_not_warned(backend: str) -> None:
    report = describe_detector_stages(backend, _coco("coco_yolo11n", None), tableware_weights=TW_DEFAULT)

    assert report["tableware_model"] == {"part_of_backend": False, "loaded": False, "path": None}
    assert report["warnings"] == []


class _LoadedWeights:
    """Stands in for ultralytics.YOLO: the CLI tests never run inference."""

    def __init__(self, weights: str, *args: object, **kwargs: object) -> None:
        self.weights = weights


def _run_cli(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, tableware_weights: Path) -> None:
    monkeypatch.setitem(sys.modules, "ultralytics", types.SimpleNamespace(YOLO=_LoadedWeights))
    cli = runpy.run_path("scripts/run_live_process.py", run_name="run_live_process_under_test")

    def fake_video_loop(**kwargs: object) -> LiveProcessResult:
        stats = PipelineStats(
            run_id=str(kwargs["run_id"]), camera_id="G421", clip_id="g421_1650_cafe_lobby",
            detector_name=kwargs["detector"].name,  # type: ignore[attr-defined]
            frames_processed=0, video_duration_ms=0, wall_time_s=0.0, effective_fps=0.0,
            mean_infer_ms=0.0, event_count=0, unknown_ms_by_table={}, final_state_by_table={},
        )
        return LiveProcessResult(stats=stats, events=[], notifications=[], analytics=None)

    cli["main"].__globals__["run_live_table_process"] = fake_video_loop
    monkeypatch.setattr(
        sys, "argv",
        ["run_live_process.py", "--config", "configs/clips/g421_1650_cafe_lobby.json",
         "--video", str(tmp_path / "clip.avi"), "--run-id", "stage_report_test",
         "--backend", "cctv_live", "--person-weights", str(tmp_path / "person.pt"),
         "--tableware-weights", str(tableware_weights), "--out-events", str(tmp_path / "events.jsonl")],
    )
    cli["main"]()


def test_cli_warns_and_reports_when_the_tableware_weights_are_missing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    missing = tmp_path / "yolov8s-worldv2-tableware.pt"

    _run_cli(monkeypatch, tmp_path, missing)

    out, err = capsys.readouterr()
    summary = json.loads(out)
    assert summary["stages"]["tableware_model"] == {"part_of_backend": True, "loaded": False, "path": str(missing)}
    assert summary["pipeline"]["detector_name"] == "coco_person"
    warning_lines = [line for line in err.splitlines() if line.startswith("WARNING")]
    assert len(warning_lines) == 1 and str(missing) in warning_lines[0]


def test_cli_reports_a_loaded_tableware_stage_without_warning(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    present = tmp_path / "yolov8s-worldv2-tableware.pt"
    present.write_bytes(b"stand-in weights")

    _run_cli(monkeypatch, tmp_path, present)

    out, err = capsys.readouterr()
    summary = json.loads(out)
    assert summary["stages"]["tableware_model"]["loaded"] is True
    assert summary["pipeline"]["detector_name"] == "cctv_live_person"
    assert "WARNING" not in err
