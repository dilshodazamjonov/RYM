"""Stage 4A.1 BoT-SORT adapter on synthetic detections (marker `vision`; no model)."""

from pathlib import Path

import pytest

from delever_visitors.core.errors import OptionalDependencyError
from delever_visitors.domain.frame_observations import FrameDetection, FrameObservationRecord
from delever_visitors.domain.observations import BoundingBox
from delever_visitors.vision.experiments.trackers import BotSortOptions, BotSortTracker
from delever_visitors.vision.optional_deps import import_bytetrack
from delever_visitors.vision.tracking.config import TrackingConfig
from delever_visitors.vision.tracking.lifecycle import TrackBook

pytestmark = pytest.mark.vision


@pytest.fixture(autouse=True)
def _require_ultralytics() -> None:
    try:
        import_bytetrack()
    except OptionalDependencyError as exc:
        pytest.skip(str(exc))


def frame(index: int, *xs: float, ts_ms: int | None = None) -> FrameObservationRecord:
    return FrameObservationRecord(
        run_id="det",
        camera_id="cam",
        frame_index=index,
        ts_ms=index * 100 if ts_ms is None else ts_ms,
        ts_source="pts",
        frame_width=1000,
        frame_height=1000,
        detections=tuple(
            FrameDetection(
                class_label="person",
                confidence=0.9,
                bbox=BoundingBox(x_min=x, y_min=0.2, x_max=x + 0.1, y_max=0.6),
                model_version="synthetic@000000000000",
            )
            for x in xs
        ),
    )


def run(records: list[FrameObservationRecord], config: TrackingConfig) -> list[str]:
    tracker = BotSortTracker(config, camera_id="cam", options=BotSortOptions())
    book = TrackBook(run_id="trk", camera_id="cam", config=config)
    ids: list[str] = []
    for record in records:
        tracked, _ = book.apply(record, tracker.update(record))
        ids.extend(t.track_id for t in tracked.observed_tracks)
    return ids


def test_botsort_keeps_separate_people_and_reports_its_implementation() -> None:
    records = [frame(i, 0.1 + 0.005 * i, 0.6 - 0.005 * i) for i in range(30)]

    ids = run(records, TrackingConfig())

    assert set(ids) == {"cam-1", "cam-2"}
    tracker = BotSortTracker(TrackingConfig(), camera_id="cam", options=BotSortOptions())
    assert tracker.implementation.startswith("BoT-SORT (Ultralytics")


def test_botsort_expires_by_video_time_like_the_bytetrack_adapter() -> None:
    records = [frame(i, 0.4) for i in range(5)] + [frame(5, 0.4, ts_ms=400 + 4_600)]

    ids = run(records, TrackingConfig(lost_track_ms=3_000))

    assert ids[-1] == "cam-2"  # a gap beyond lost_track_ms ends the identity


def test_reid_and_motion_compensation_need_frames(tmp_path: Path) -> None:
    weights = tmp_path / "w.pt"
    weights.write_bytes(b"x")

    with pytest.raises(ValueError, match="decoded frames"):
        BotSortTracker(
            TrackingConfig(), camera_id="cam", options=BotSortOptions(gmc_method="sparseOptFlow")
        )
    with pytest.raises(ValueError, match=r"local \.pt"):
        BotSortOptions(reid_model=tmp_path / "missing.pt")
    assert BotSortOptions(reid_model=weights).needs_frames
