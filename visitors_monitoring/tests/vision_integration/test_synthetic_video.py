"""Real OpenCV decoding of a generated 25 fps clip (no model, no GPU, no downloads)."""

import json
from pathlib import Path
from typing import Any

import pytest

from delever_visitors.core.errors import VideoOpenError
from delever_visitors.domain.frame_observations import parse_frame_record
from delever_visitors.domain.observations import BoundingBox, DetectionObservation
from delever_visitors.vision.detection.yolo import DetectorConfig
from delever_visitors.vision.export.observations import OutputPaths
from delever_visitors.vision.sampling import SamplingConfig
from delever_visitors.vision.sources.recorded import RecordedVideoSource
from delever_visitors.vision.worker import (
    EXIT_PARTIAL,
    DetectionJob,
    SourceSpec,
    main,
    run_detection,
    validate_source,
)

pytestmark = pytest.mark.vision

FPS = 25.0
FRAMES = 50
WIDTH, HEIGHT = 160, 120


@pytest.fixture
def synthetic_clip(tmp_path: Path, cv2_module: Any, numpy_module: Any) -> Path:
    path = tmp_path / "synthetic.avi"
    writer = cv2_module.VideoWriter(
        str(path), cv2_module.VideoWriter_fourcc(*"MJPG"), FPS, (WIDTH, HEIGHT)
    )
    if not writer.isOpened():
        pytest.skip("this OpenCV build cannot write MJPG/AVI test clips")
    for index in range(FRAMES):
        frame = numpy_module.full((HEIGHT, WIDTH, 3), (index * 5) % 255, dtype=numpy_module.uint8)
        writer.write(frame)
    writer.release()
    return path


def source_for(path: Path) -> RecordedVideoSource:
    return RecordedVideoSource(path, run_id="synthetic", camera_id="synthetic_cam")


def test_decoding_metadata_and_timestamps(synthetic_clip: Path) -> None:
    with source_for(synthetic_clip) as source:
        metadata = source.open()
        frames = list(source.frames())
        timing = source.timing_stats

    assert metadata.nominal_fps == pytest.approx(FPS)
    assert (metadata.width, metadata.height) == (WIDTH, HEIGHT)
    assert len(frames) == FRAMES
    assert [frame.frame_index for frame in frames] == list(range(FRAMES))
    timestamps = [frame.ts_ms for frame in frames]
    assert timestamps == sorted(set(timestamps))
    # Within 1 ms of the constant-rate grid, whichever clock was used.
    assert all(abs(ts - index * 40) <= 1 for index, ts in enumerate(timestamps))
    assert source.end_reason == "eof"
    assert timing is not None
    assert timing.frames == FRAMES


def test_validation_samples_ten_fps(synthetic_clip: Path) -> None:
    result = validate_source(
        source_for(synthetic_clip), SamplingConfig(target_fps=10.0), run_id="synthetic"
    )

    assert result["status"] == "completed"
    assert result["frames_decoded"] == FRAMES
    assert result["frames_selected"] == 20  # 0..1960 ms -> slots 0, 100, ..., 1900
    assert result["timing"]["quality"] in {"exact", "mostly_exact", "degraded"}


class _OnePerson:
    model_version = "synthetic@000000000000"

    def detect(
        self, frame: Any, *, camera_id: str, frame_id: int, ts_ms: int
    ) -> list[DetectionObservation]:
        return [
            DetectionObservation(
                camera_id=camera_id,
                frame_id=frame_id,
                ts_ms=ts_ms,
                bbox=BoundingBox(x_min=0.25, y_min=0.25, x_max=0.5, y_max=0.9),
                class_name="person",
                confidence=0.9,
                model_version=self.model_version,
            )
        ]


def test_export_and_annotated_video(tmp_path: Path, synthetic_clip: Path, cv2_module: Any) -> None:
    job = DetectionJob(
        run_id="synthetic",
        camera_id="synthetic_cam",
        source=SourceSpec("file", str(synthetic_clip)),
        sampling=SamplingConfig(target_fps=5.0),
        detector=DetectorConfig(weights=tmp_path / "unused.pt", device="cpu"),
        output_dir=tmp_path / "outputs",
        annotate=True,
    )

    try:
        report = run_detection(job, detector=_OnePerson())
    except VideoOpenError:
        pytest.skip("this OpenCV build cannot write mp4v video")

    paths = OutputPaths.for_run(tmp_path / "outputs", "synthetic", "synthetic_cam")
    records = [
        parse_frame_record(line)
        for line in paths.observations.read_text(encoding="utf-8").splitlines()
    ]
    assert report.status == "completed"
    assert len(records) == report.processing.frames_processed == 10
    assert all(len(record.detections) == 1 for record in records)
    assert paths.annotated_video.is_file()
    capture = cv2_module.VideoCapture(str(paths.annotated_video))
    try:
        written = int(capture.get(cv2_module.CAP_PROP_FRAME_COUNT))
    finally:
        capture.release()
    # Held frames fill the 25 fps output timeline: about 2 s of video, not 10 frames.
    assert written >= 45


def test_frames_command_extracts_original_resolution_stills(
    tmp_path: Path, synthetic_clip: Path, cv2_module: Any
) -> None:
    output_dir = tmp_path / "calibration"

    code = main(
        [
            "frames",
            "--video",
            str(synthetic_clip),
            "--camera-id",
            "synthetic_cam",
            "--run-id",
            "cal_test",
            "--at",
            "0",
            "1",
            "1.48",
            "5",  # beyond the 2 s clip
            "--output-dir",
            str(output_dir),
            "--grid",
            "--contact-sheet",
        ]
    )

    root = output_dir / "synthetic_cam" / "cal_test"
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    extracted = [entry for entry in manifest["frames"] if entry["status"] == "extracted"]
    assert code == EXIT_PARTIAL
    assert [entry["frame_index"] for entry in extracted] == [0, 25, 37]
    assert all(abs(entry["offset_ms"]) <= 20 for entry in extracted)
    missing = [e["requested_s"] for e in manifest["frames"] if e["status"] == "out_of_range"]
    assert missing == [5.0]
    for entry in extracted:
        clean = cv2_module.imread(str(root / entry["clean_file"]))
        assert clean.shape[:2] == (HEIGHT, WIDTH)  # original resolution
        assert (root / entry["grid_file"]).is_file()
    assert (root / "contact_sheet.png").is_file()
