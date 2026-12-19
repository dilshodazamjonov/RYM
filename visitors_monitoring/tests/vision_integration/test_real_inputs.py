"""Your own footage and weights (skipped unless DELEVER_VISITORS_TEST_VIDEO / _WEIGHTS are set).

These tests check plumbing and contracts only. They make no claim about
detection accuracy or speed, which depend on the footage, model and hardware.
"""

import json
from pathlib import Path
from typing import Any

import pytest

from delever_visitors.domain.frame_observations import parse_frame_record
from delever_visitors.vision.detection.yolo import DetectorConfig
from delever_visitors.vision.export.observations import OutputPaths
from delever_visitors.vision.sampling import SamplingConfig
from delever_visitors.vision.sources.recorded import RecordedVideoSource
from delever_visitors.vision.worker import (
    EXIT_OK,
    DetectionJob,
    SourceSpec,
    inspect_source,
    main,
    run_detection,
    validate_source,
)

pytestmark = pytest.mark.vision


def source_for(path: Path) -> RecordedVideoSource:
    return RecordedVideoSource(path, run_id="vision_test", camera_id="test_cam")


def test_inspect(real_video: Path) -> None:
    result = inspect_source(source_for(real_video))

    assert result["decodable"] is True
    assert result["first_frame"]["width"] > 0


def test_validate_first_ten_seconds(real_video: Path) -> None:
    result = validate_source(
        source_for(real_video), SamplingConfig(target_fps=10.0, end_ms=10_000), run_id="vision_test"
    )

    assert result["status"] == "completed"
    assert result["frames_selected"] > 0
    selected = [frame["ts_ms"] for frame in result["first_selected_frames"]]
    assert selected == sorted(set(selected))


def test_detect_short_segment(
    tmp_path: Path, real_video: Path, real_weights: Path, test_device: str
) -> None:
    job = DetectionJob(
        run_id="vision_test",
        camera_id="test_cam",
        source=SourceSpec("file", str(real_video)),
        sampling=SamplingConfig(target_fps=5.0, max_frames=25),
        detector=DetectorConfig(weights=real_weights, device=test_device),
        output_dir=tmp_path,
    )

    report = run_detection(job)

    paths = OutputPaths.for_run(tmp_path, "vision_test", "test_cam")
    lines = paths.observations.read_text(encoding="utf-8").splitlines()
    records = [parse_frame_record(line) for line in lines]
    assert report.status == "completed"
    assert len(records) == report.processing.frames_processed > 0
    assert [r.ts_ms for r in records] == sorted({r.ts_ms for r in records})
    assert all(d.class_label.lower() == "person" for r in records for d in r.detections)
    assert report.inference is not None
    assert report.inference.device.startswith(("cpu", "cuda"))
    processing = report.processing
    assert processing.raw_person_detections == sum(len(r.detections) for r in records)
    assert processing.frames_without_detections == sum(1 for r in records if not r.detections)
    assert report.metadata_check.frame_count_status in {"not_comparable", "exceeded"}


def test_calibration_frames(tmp_path: Path, real_video: Path, cv2_module: Any) -> None:
    code = main(
        [
            "frames",
            "--video",
            str(real_video),
            "--camera-id",
            "test_cam",
            "--run-id",
            "vision_test",
            "--at",
            "0",
            "2",
            "--output-dir",
            str(tmp_path),
            "--grid",
        ]
    )

    root = tmp_path / "test_cam" / "vision_test"
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    assert code == EXIT_OK
    assert [entry["status"] for entry in manifest["frames"]] == ["extracted", "extracted"]
    for entry in manifest["frames"]:
        image = cv2_module.imread(str(root / entry["clean_file"]))
        assert image.shape[:2] == (entry["height"], entry["width"])
