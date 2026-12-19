"""ByteTrack behaviour through the adapter, on synthetic detections (marker `vision`).

These are algorithm-dependent tests: they use Ultralytics' real `BYTETracker`
(NumPy, `lap`) but no model, GPU or footage. Scenes are built so that the
expected outcome is unambiguous (clear spatial separation, slow motion, short
gaps); they make no claim about tracking quality on real footage. Frames are
1000 x 1000 px at 10 FPS (100 ms apart) unless a test says otherwise.
"""

from pathlib import Path
from typing import Any

import pytest

from delever_visitors.core.errors import (
    OptionalDependencyError,
    TrackingError,
    VideoOpenError,
)
from delever_visitors.domain.frame_observations import (
    FrameDetection,
    FrameObservationRecord,
    dump_frame_record,
    parse_frame_record,
)
from delever_visitors.domain.observations import BoundingBox, DetectionObservation
from delever_visitors.domain.tracks import TrackedFrameRecord, TrackSummary
from delever_visitors.vision.detection.yolo import DetectorConfig
from delever_visitors.vision.optional_deps import import_bytetrack
from delever_visitors.vision.sampling import SamplingConfig
from delever_visitors.vision.tracking.bytetrack import ByteTrackTracker
from delever_visitors.vision.tracking.config import TrackingConfig
from delever_visitors.vision.tracking.export import TrackingPaths
from delever_visitors.vision.tracking.lifecycle import TrackBook
from delever_visitors.vision.tracking.run import (
    ReplayJob,
    VideoTrackingJob,
    run_tracking_replay,
    run_tracking_video,
)
from delever_visitors.vision.worker import DetectionJob, SourceSpec

pytestmark = pytest.mark.vision

MODEL = "synthetic@000000000000"


@pytest.fixture(autouse=True)
def _require_bytetrack() -> None:
    try:
        import_bytetrack()
    except OptionalDependencyError as exc:
        pytest.skip(str(exc))


def person(
    x: float, y: float = 0.2, *, confidence: float = 0.9, w: float = 0.1, h: float = 0.4
) -> FrameDetection:
    return FrameDetection(
        class_label="person",
        confidence=confidence,
        bbox=BoundingBox(x_min=x, y_min=y, x_max=x + w, y_max=y + h),
        model_version=MODEL,
    )


def frame(
    index: int, *detections: FrameDetection, ts_ms: int | None = None, camera: str = "cam"
) -> FrameObservationRecord:
    return FrameObservationRecord(
        run_id="det",
        camera_id=camera,
        frame_index=index * 3,
        ts_ms=index * 100 if ts_ms is None else ts_ms,
        ts_source="pts",
        frame_width=1000,
        frame_height=1000,
        detections=detections,
    )


def run(
    records: list[FrameObservationRecord],
    config: TrackingConfig | None = None,
    *,
    include_predicted: bool = False,
    camera: str = "cam",
) -> tuple[list[TrackedFrameRecord], list[TrackSummary]]:
    config = config or TrackingConfig()
    tracker = ByteTrackTracker(config, camera_id=camera)
    book = TrackBook(
        run_id="trk", camera_id=camera, config=config, include_predicted=include_predicted
    )
    tracked: list[TrackedFrameRecord] = []
    summaries: list[TrackSummary] = []
    for record in records:
        result, ended = book.apply(record, tracker.update(record))
        tracked.append(result)
        summaries.extend(ended)
    summaries.extend(book.finish())
    return tracked, summaries


def identity_of(tracked: TrackedFrameRecord, box: BoundingBox) -> str | None:
    """The track observed on exactly this detection box (observations keep the box)."""
    for track in tracked.observed_tracks:
        if track.bbox == box:
            return track.track_id
    return None


def confirmed_ids(summaries: list[TrackSummary]) -> set[str]:
    return {summary.track_id for summary in summaries if summary.confirmed}


def test_one_moving_person_keeps_one_identity() -> None:
    records = [frame(i, person(0.1 + 0.005 * i)) for i in range(30)]

    tracked, summaries = run(records)

    assert all(len(t.observed_tracks) == 1 for t in tracked)
    assert {t.observed_tracks[0].track_id for t in tracked} == {"cam-1"}
    assert all(t.observed_tracks[0].status == "confirmed" for t in tracked)
    (summary,) = summaries
    assert summary.observation_count == 30
    assert summary.end_reason == "run_ended"
    assert summary.recoveries == 0


def test_independent_people_keep_separate_identities() -> None:
    records = [
        frame(
            i,
            person(0.05 + 0.01 * i, 0.02, h=0.28),  # walks right
            person(0.80 - 0.01 * i, 0.36, h=0.28),  # walks left
            person(0.45, 0.70, h=0.28),  # stands still
        )
        for i in range(30)
    ]

    tracked, summaries = run(records)

    identities: list[set[str | None]] = [set(), set(), set()]
    for record, result in zip(records, tracked, strict=True):
        for slot, detection in enumerate(record.detections):
            identities[slot].add(identity_of(result, detection.bbox))
    assert all(len(ids) == 1 and None not in ids for ids in identities)
    assert len(set.union(*identities)) == 3
    assert len(confirmed_ids(summaries)) == 3


def test_stationary_person_with_varying_confidence_keeps_one_identity() -> None:
    records = [frame(i, person(0.4, confidence=0.35 if i % 2 else 0.9)) for i in range(50)]

    tracked, summaries = run(records)

    assert {t.observed_tracks[0].track_id for t in tracked} == {"cam-1"}
    assert len(summaries) == 1


def test_crossing_people_with_vertical_offset_keep_their_identities() -> None:
    records = [
        frame(i, person(0.10 + 0.02 * i, 0.10), person(0.80 - 0.02 * i, 0.40)) for i in range(36)
    ]

    tracked, summaries = run(records)

    pairs = list(zip(records, tracked, strict=True))
    walking_right = {identity_of(result, record.detections[0].bbox) for record, result in pairs}
    walking_left = {identity_of(result, record.detections[1].bbox) for record, result in pairs}
    assert len(walking_right) == 1
    assert len(walking_left) == 1
    assert walking_right.isdisjoint(walking_left)
    assert None not in walking_right | walking_left
    assert len(confirmed_ids(summaries)) == 2


def test_short_occlusion_recovers_the_same_identity() -> None:
    records = [
        frame(i, person(0.3 + 0.005 * i)) if not 10 <= i <= 12 else frame(i) for i in range(25)
    ]

    tracked, summaries = run(records)

    seen = {t.observed_tracks[0].track_id for t in tracked if t.observed_tracks}
    assert seen == {"cam-1"}
    assert all(not tracked[i].tracks for i in (10, 11, 12))  # empty frames: no observations
    (summary,) = summaries
    assert (summary.lost_episodes, summary.recoveries) == (1, 1)
    assert summary.longest_gap_ms == 400  # 900 ms -> 1300 ms
    assert summary.observation_count == 22


def test_long_disappearance_expires_the_track() -> None:
    present = [frame(i, person(0.4)) for i in range(5)]  # 0 ... 400 ms
    absent = [frame(i) for i in range(5, 45)]  # 500 ... 4400 ms
    back = [frame(i, person(0.4)) for i in range(45, 50)]

    tracked, summaries = run([*present, *absent, *back], TrackingConfig(lost_track_ms=3_000))

    first, second = summaries
    assert first.track_id == "cam-1"
    assert first.end_reason == "expired"
    assert first.last_observed_ts_ms == 400
    assert second.track_id == "cam-2"  # a new anonymous identity, never cam-1 again
    assert {t.observed_tracks[0].track_id for t in tracked[45:]} == {"cam-2"}


@pytest.mark.parametrize(("gap_ms", "same_identity"), [(2_000, True), (4_600, False)])
def test_timestamp_gaps_are_measured_in_video_time(gap_ms: int, same_identity: bool) -> None:
    before = [frame(i, person(0.4)) for i in range(5)]  # 0 ... 400 ms
    after = frame(5, person(0.4), ts_ms=400 + gap_ms)  # one processed frame later

    tracked, summaries = run([*before, after], TrackingConfig(lost_track_ms=3_000))

    final = tracked[-1].observed_tracks[0].track_id
    assert (final == "cam-1") is same_identity
    if not same_identity:
        assert summaries[0].end_reason == "expired"


def test_low_confidence_detections_extend_a_tracked_track() -> None:
    records = [
        frame(i, person(0.3 + 0.005 * i, confidence=0.9 if i < 10 else 0.2)) for i in range(20)
    ]

    tracked, summaries = run(records)

    assert {t.observed_tracks[0].track_id for t in tracked} == {"cam-1"}
    assert [t.observed_tracks[0].confidence for t in tracked[10:]] == [pytest.approx(0.2)] * 10
    (summary,) = summaries
    assert summary.low_confidence_observations == 10


def test_low_confidence_detections_never_start_tracks() -> None:
    alone = [frame(i, person(0.4, confidence=0.2)) for i in range(20)]
    beside = [frame(i, person(0.1), person(0.7, confidence=0.25)) for i in range(20)]

    tracked_alone, summaries_alone = run(alone)
    tracked_beside, summaries_beside = run(beside)

    assert all(t.tracks == () for t in tracked_alone)
    assert summaries_alone == []
    assert [s.track_id for s in summaries_beside] == ["cam-1"]
    assert all(len(t.observed_tracks) == 1 for t in tracked_beside)


def test_low_confidence_detections_do_not_revive_a_lost_track() -> None:
    records = [
        *[frame(i, person(0.4)) for i in range(5)],
        *[frame(i) for i in range(5, 7)],  # lost
        *[frame(i, person(0.4, confidence=0.2)) for i in range(7, 15)],
    ]

    tracked, summaries = run(records)

    assert all(not t.observed_tracks for t in tracked[5:])
    assert len(summaries) == 1


def test_a_single_duplicate_box_does_not_become_a_confirmed_track() -> None:
    records = [frame(i, person(0.3 + 0.005 * i)) for i in range(12)]
    records[5] = frame(5, person(0.325), person(0.33, confidence=0.85))

    tracked, summaries = run(records)

    assert {t.status for t in tracked[5].observed_tracks} == {"confirmed", "tentative"}
    assert len(tracked[6].observed_tracks) == 1
    assert len(summaries) == 2
    assert confirmed_ids(summaries) == {"cam-1"}
    (duplicate,) = [s for s in summaries if not s.confirmed]
    assert duplicate.end_reason == "unconfirmed"
    assert duplicate.observation_count == 1


def test_cameras_are_tracked_independently() -> None:
    door = ByteTrackTracker(TrackingConfig(), camera_id="door")
    hall = ByteTrackTracker(TrackingConfig(), camera_id="hall")
    door_book = TrackBook(run_id="trk", camera_id="door", config=TrackingConfig())
    hall_book = TrackBook(run_id="trk", camera_id="hall", config=TrackingConfig())

    for i in range(5):
        door_record = frame(i, person(0.2), camera="door")
        hall_record = frame(i, person(0.2), person(0.6), camera="hall")
        door_result, _ = door_book.apply(door_record, door.update(door_record))
        hall_result, _ = hall_book.apply(hall_record, hall.update(hall_record))

    assert [t.track_id for t in door_result.tracks] == ["door-1"]
    assert sorted(t.track_id for t in hall_result.tracks) == ["hall-1", "hall-2"]
    with pytest.raises(TrackingError, match="camera"):
        door.update(frame(5, person(0.2), camera="hall"))


def test_each_run_starts_with_fresh_identities() -> None:
    config = TrackingConfig()
    first = ByteTrackTracker(config, camera_id="cam")
    first_book = TrackBook(run_id="run1", camera_id="cam", config=config)
    for i in range(3):
        record = frame(i, person(0.2))
        first_book.apply(record, first.update(record))

    tracked, _ = run([frame(i, person(0.2)) for i in range(3)])  # a second, fresh run
    record = frame(3, person(0.2), person(0.6))
    result, _ = first_book.apply(record, first.update(record))

    assert tracked[0].observed_tracks[0].track_id == "cam-1"
    # The first run is unaffected by the second one: no ID is reissued or reset.
    assert sorted(t.track_id for t in result.observed_tracks) == ["cam-1", "cam-2"]


def test_predicted_positions_stay_inside_the_frame() -> None:
    moving = [frame(i, person(0.70 + 0.02 * i)) for i in range(10)]  # towards the right edge
    gone = [frame(i) for i in range(10, 20)]

    tracked, _ = run([*moving, *gone], include_predicted=True)

    predictions = [t for record in tracked for t in record.tracks if not t.observed]
    assert predictions  # the lost track is predicted at least while near the frame
    for track in predictions:
        box = track.bbox
        assert 0.0 <= box.x_min < box.x_max <= 1.0
        assert 0.0 <= box.y_min < box.y_max <= 1.0
        assert 0.0 <= track.bottom_center.x <= 1.0
        assert track.confidence is None
        assert track.status == "lost"
        assert track.last_observed_ts_ms == 900
        assert track.observation_count == 10


# --- Adapter audit (Stage 4A verification) ----------------------------------------------


def test_detection_indices_follow_people_when_low_and_high_boxes_interleave() -> None:
    steady = [frame(i, person(0.1), person(0.45), person(0.8)) for i in range(5)]
    mixed = []
    for i in range(5, 15):
        # P1 and P3 fall into ByteTrack's low band; their order in the record changes.
        boxes = [person(0.8, confidence=0.25), person(0.45), person(0.1, confidence=0.2)]
        mixed.append(frame(i, *(reversed(boxes) if i % 2 else boxes)))

    tracked, summaries = run([*steady, *mixed])

    positions: dict[str, set[float]] = {}
    for result in tracked:
        for track in result.observed_tracks:
            positions.setdefault(track.track_id, set()).add(round(track.bbox.x_min, 3))
    assert positions == {"cam-1": {0.1}, "cam-2": {0.45}, "cam-3": {0.8}}
    assert sum(s.low_confidence_observations for s in summaries) == 20


def test_a_detection_index_that_misses_its_detection_is_refused() -> None:
    config = TrackingConfig()
    tracker = ByteTrackTracker(config, camera_id="cam")
    for i in range(3):
        tracker.update(frame(i, person(0.1, confidence=0.9), person(0.6, confidence=0.8)))
    backend = tracker._tracker
    original = backend.update

    def swapped_indices(*args: Any, **kwargs: Any) -> Any:
        output = original(*args, **kwargs)
        first, second = backend.tracked_stracks
        first.idx, second.idx = second.idx, first.idx  # what a subset-space index looks like
        return output

    backend.update = swapped_indices
    with pytest.raises(TrackingError, match="detection index"):
        tracker.update(frame(3, person(0.1, confidence=0.9), person(0.6, confidence=0.8)))


def test_first_frame_tracks_are_confirmed_at_once_and_later_ones_need_a_second_match() -> None:
    immediate, _ = run([frame(i, person(0.4)) for i in range(2)])
    later, _ = run([frame(0), *[frame(i, person(0.4)) for i in range(1, 3)]])

    assert [t.tracks[0].status for t in immediate] == ["confirmed", "confirmed"]
    assert [[o.status for o in t.tracks] for t in later] == [[], ["tentative"], ["confirmed"]]


def test_overlapping_tracked_and_lost_tracks_are_merged_once() -> None:
    together = [frame(i, person(0.40), person(0.405, confidence=0.88)) for i in range(12)]
    alone = [frame(i, person(0.40)) for i in range(12, 20)]

    tracked, summaries = run([*together, *alone])

    assert all(len(t.observed_tracks) == 2 for t in tracked[1:12])
    assert all(len(t.observed_tracks) == 1 for t in tracked[12:])
    reasons = sorted(s.end_reason for s in summaries)
    assert reasons == ["merged_duplicate", "run_ended"]
    assert all(s.confirmed for s in summaries)


@pytest.mark.parametrize(("gap_ms", "same_identity"), [(1_000, True), (1_001, False)])
def test_expiry_keeps_a_track_exactly_at_the_limit(gap_ms: int, same_identity: bool) -> None:
    records = [frame(0, person(0.4)), frame(1, person(0.4)), frame(2, ts_ms=150)]
    records.append(frame(3, person(0.4), ts_ms=100 + gap_ms))  # last seen at 100 ms

    tracked, _ = run(records, TrackingConfig(lost_track_ms=1_000))

    assert (tracked[-1].observed_tracks[0].track_id == "cam-1") is same_identity


def test_tentative_tracks_cut_by_a_long_gap_end_unconfirmed() -> None:
    records = [
        frame(0, person(0.1)),
        frame(1, person(0.1), person(0.6)),  # person at 0.6 is tentative
        frame(2, person(0.1), ts_ms=5_000),
    ]

    _, summaries = run(records, TrackingConfig(lost_track_ms=3_000))

    assert [(s.track_id, s.confirmed, s.end_reason) for s in summaries] == [
        ("cam-1", True, "expired"),
        ("cam-2", False, "unconfirmed"),
        ("cam-3", False, "run_ended"),
    ]


def test_expired_tracks_leave_the_trackers_collections() -> None:
    config = TrackingConfig(lost_track_ms=1_000)
    tracker = ByteTrackTracker(config, camera_id="cam")
    book = TrackBook(run_id="trk", camera_id="cam", config=config)
    records = [frame(i, person(0.4)) for i in range(5)] + [frame(i) for i in range(5, 20)]

    for record in records:
        book.apply(record, tracker.update(record))

    backend = tracker._tracker
    assert (backend.tracked_stracks, backend.lost_stracks) == ([], [])
    assert book.active_tracks == 0


def test_tracker_state_stays_bounded_over_a_long_run() -> None:
    config = TrackingConfig(lost_track_ms=1_000)
    tracker = ByteTrackTracker(config, camera_id="cam")
    book = TrackBook(run_id="trk", camera_id="cam", config=config)
    backend = tracker._tracker
    largest_pool = 0
    for i in range(2_500):
        # A new person every 2 s, visible for 0.5 s; the previous one expires 1 s after
        # it was last seen, before the next one appears.
        detections = [person(0.1 + 0.3 * ((i // 20) % 3))] if i % 20 < 5 else []
        record = frame(i, *detections)
        book.apply(record, tracker.update(record))
        largest_pool = max(largest_pool, len(backend.tracked_stracks) + len(backend.lost_stracks))

    assert book.stats.tracks_created == 125
    assert book.stats.ended_expired == 125  # the last one too: 1.5 s before the run ends
    assert largest_pool == 1
    assert book.active_tracks == 0
    assert len(backend.removed_stracks) <= 1_000


def test_a_stationary_lost_track_is_predicted_on_its_last_box() -> None:
    def wide(index: int, *detections: FrameDetection) -> FrameObservationRecord:
        return frame(index, *detections).model_copy(
            update={"frame_width": 1920, "frame_height": 1072}
        )

    seen = [wide(i, person(0.25, 0.1, w=0.2, h=0.5)) for i in range(10)]

    tracked, _ = run([*seen, wide(10)], include_predicted=True)

    (prediction,) = tracked[-1].tracks
    assert prediction.position_source == "predicted"
    box = prediction.bbox
    assert (box.x_min, box.y_min, box.x_max, box.y_max) == pytest.approx(
        (0.25, 0.1, 0.45, 0.6), abs=1e-6
    )


# --- Replay and direct video ---------------------------------------------------------


def _scene() -> list[FrameObservationRecord]:
    records = []
    for i in range(40):
        detections = [person(0.05 + 0.01 * i, 0.05, h=0.3)]
        if not 15 <= i <= 17:  # second person briefly hidden
            detections.append(person(0.7 - 0.005 * i, 0.5, h=0.3))
        if i % 7 == 3:
            detections.append(person(0.4, 0.5, confidence=0.15, h=0.3))  # weak box
        records.append(frame(i, *detections))
    return records


def test_replay_is_deterministic(tmp_path: Path) -> None:
    observations = tmp_path / "det.jsonl"
    observations.write_text("".join(dump_frame_record(r) + "\n" for r in _scene()), "utf-8")

    for name in ("a", "b"):
        run_tracking_replay(
            ReplayJob(
                run_id="trk",
                observations=observations,
                tracking=TrackingConfig(),
                sampling=SamplingConfig(target_fps=None),
                output_dir=tmp_path / name,
            )
        )

    first = TrackingPaths(tmp_path / "a", "trk", "cam")
    second = TrackingPaths(tmp_path / "b", "trk", "cam")
    assert first.frames.read_bytes() == second.frames.read_bytes()
    assert first.summaries.read_bytes() == second.summaries.read_bytes()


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
        image = numpy_module.full((HEIGHT, WIDTH, 3), (index * 5) % 255, dtype=numpy_module.uint8)
        writer.write(image)
    writer.release()
    return path


class _WalkingPerson:
    """Fake detector: one person walking right, 0.004 of the width per 40 ms frame."""

    model_version = MODEL

    def detect(
        self, frame: Any, *, camera_id: str, frame_id: int, ts_ms: int
    ) -> list[DetectionObservation]:
        x = 0.1 + 0.004 * frame_id
        return [
            DetectionObservation(
                camera_id=camera_id,
                frame_id=frame_id,
                ts_ms=ts_ms,
                bbox=BoundingBox(x_min=x, y_min=0.2, x_max=x + 0.25, y_max=0.9),
                class_name="person",
                confidence=0.9,
                model_version=MODEL,
            )
        ]


def test_video_tracking_and_annotated_replay(
    tmp_path: Path, synthetic_clip: Path, cv2_module: Any
) -> None:
    out = tmp_path / "outputs"
    job = VideoTrackingJob(
        detection=DetectionJob(
            run_id="trk",
            camera_id="cam",
            source=SourceSpec("file", str(synthetic_clip)),
            sampling=SamplingConfig(target_fps=10.0),
            detector=DetectorConfig(weights=tmp_path / "unused.pt", device="cpu", confidence=0.1),
            output_dir=out,
        ),
        tracking=TrackingConfig(),
        annotate=True,
    )

    try:
        report = run_tracking_video(job, detector=_WalkingPerson())
    except VideoOpenError:
        pytest.skip("this OpenCV build cannot write mp4v video")

    paths = TrackingPaths(out, "trk", "cam")
    observations = out / "observations" / "trk" / "cam.jsonl"
    lines = paths.frames.read_text("utf-8").splitlines()
    detection_lines = observations.read_text("utf-8").splitlines()
    detections = [parse_frame_record(line) for line in detection_lines]
    assert report.status == "completed"
    assert report.source.mode == "video"
    assert len(lines) == len(detections) == report.diagnostics.frames_processed == 20
    assert report.counts.confirmed_track_ids == 1
    assert report.outputs["report"].endswith("cam.json")  # the detection report
    assert report.outputs["tracking_report"].endswith("cam.tracking.json")

    def frame_count(path: Path) -> int:
        capture = cv2_module.VideoCapture(str(path))
        try:
            return int(capture.get(cv2_module.CAP_PROP_FRAME_COUNT))
        finally:
            capture.release()

    # 20 frames tracked at 10 FPS, video written at the clip's 25 FPS: about 2 s.
    assert frame_count(paths.annotated_video) >= 45

    replay = run_tracking_replay(
        ReplayJob(
            run_id="trk_replay",
            observations=observations,
            tracking=TrackingConfig(),
            sampling=SamplingConfig(target_fps=None),
            output_dir=out,
            annotate=True,
            video=synthetic_clip,
        )
    )
    replay_paths = TrackingPaths(out, "trk_replay", "cam")
    assert replay.status == "completed"
    assert replay.source.detection_report is not None  # found next to the observations
    assert replay_paths.frames.read_text("utf-8").count("\n") == 20
    assert frame_count(replay_paths.annotated_video) >= 45
