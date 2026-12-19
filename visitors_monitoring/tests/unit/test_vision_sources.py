"""Recorded and live video sources with fake decoders (no OpenCV, no files decoded)."""

import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from delever_visitors.core.errors import (
    LiveSourceUnavailableError,
    TimestampError,
    VideoDecodeError,
    VideoOpenError,
    VideoSourceNotFoundError,
)
from delever_visitors.vision.frames import (
    SourceMetadata,
    VideoFrame,
    assess_frame_count,
    check_metadata,
)
from delever_visitors.vision.sources.capture import Capture, CaptureProperty, redact_source
from delever_visitors.vision.sources.live import (
    LatestFrameBuffer,
    LiveCaptureReader,
    LiveVideoSource,
    ReconnectPolicy,
)
from delever_visitors.vision.sources.recorded import RecordedVideoSource


@dataclass
class FakeImage:
    shape: tuple[int, ...] = (720, 1280, 3)


@dataclass
class FakeCapture:
    """Scripted decoder: `frames` are (image or None, pts) pairs; then end of file."""

    frames: list[tuple[Any, float | None]] = field(default_factory=list)
    properties: dict[CaptureProperty, float | None] = field(default_factory=dict)
    opened: bool = True
    fail_read_at: int | None = None
    released: int = 0
    reads: int = 0
    _position: float | None = None

    def is_opened(self) -> bool:
        return self.opened

    def read(self) -> tuple[bool, Any]:
        if self.fail_read_at is not None and self.reads == self.fail_read_at:
            raise RuntimeError("decoder exploded")
        if self.reads >= len(self.frames):
            return False, None
        image, pts = self.frames[self.reads]
        self.reads += 1
        self._position = pts
        return image is not None, image

    def get(self, prop: CaptureProperty) -> float | None:
        if prop is CaptureProperty.POS_MSEC:
            return self._position
        return self.properties.get(prop)

    def backend_name(self) -> str | None:
        return "FAKE"

    def release(self) -> None:
        self.released += 1


def standard_properties(fps: float | None = 25.0, count: float | None = None) -> dict[Any, Any]:
    return {
        CaptureProperty.FRAME_WIDTH: 1280.0,
        CaptureProperty.FRAME_HEIGHT: 720.0,
        CaptureProperty.FPS: fps,
        CaptureProperty.FRAME_COUNT: count,
    }


def file_frames(count: int, step_ms: float = 40.0) -> list[tuple[Any, float | None]]:
    return [(FakeImage(), index * step_ms) for index in range(count)]


def live_frames(count: int) -> list[tuple[Any, float | None]]:
    """Live captures report no usable position."""
    return [(FakeImage(), None) for _ in range(count)]


@pytest.fixture
def video_file(tmp_path: Path) -> Path:
    path = tmp_path / "clip.mp4"
    path.write_bytes(b"not decoded by the fake")
    return path


def recorded(path: Path, capture: FakeCapture, **kwargs: Any) -> RecordedVideoSource:
    return RecordedVideoSource(
        path, run_id="demo1", camera_id="door", capture_factory=lambda _target: capture, **kwargs
    )


# --- Recorded: opening ----------------------------------------------------------------------


def test_missing_file(tmp_path: Path) -> None:
    source = recorded(tmp_path / "absent.mp4", FakeCapture())

    with pytest.raises(VideoSourceNotFoundError, match="not found"):
        source.open()


def test_directory_is_not_a_video(tmp_path: Path) -> None:
    with pytest.raises(VideoSourceNotFoundError, match="regular file"):
        recorded(tmp_path, FakeCapture()).open()


def test_decoder_refusing_the_file(video_file: Path) -> None:
    capture = FakeCapture(opened=False)

    with pytest.raises(VideoOpenError, match="does not support"):
        recorded(video_file, capture).open()
    assert capture.released == 1


def test_metadata(video_file: Path) -> None:
    capture = FakeCapture(file_frames(3), standard_properties(fps=25.0, count=250.0))

    metadata = recorded(video_file, capture).open()

    assert (metadata.width, metadata.height) == (1280, 720)
    assert metadata.nominal_fps == 25.0
    assert metadata.reported_frame_count == 250
    assert metadata.reported_duration_ms == 10_000
    assert metadata.source_type == "file"
    assert metadata.camera_id == "door"
    assert metadata.backend == "FAKE"


@pytest.mark.parametrize("bad", [0.0, -1.0, float("nan"), float("inf"), None])
def test_invalid_metadata_becomes_unknown(video_file: Path, bad: float | None) -> None:
    properties: dict[CaptureProperty, float | None] = {
        prop: bad for prop in CaptureProperty if prop is not CaptureProperty.POS_MSEC
    }
    source = recorded(video_file, FakeCapture(file_frames(2), properties))

    metadata = source.open()

    assert metadata.width is None
    assert metadata.nominal_fps is None
    assert metadata.reported_frame_count is None
    assert metadata.reported_duration_ms is None
    assert source.warnings


def test_understated_frame_count_never_stops_decoding(video_file: Path) -> None:
    # The CAVIAR case: the container claimed 17 frames (680 ms at 25 fps) for a
    # one-minute clip. Every real frame must still be decoded and timestamped.
    capture = FakeCapture(file_frames(1500), standard_properties(fps=25.0, count=17.0))

    with recorded(video_file, capture) as source:
        metadata = source.open()
        frames = list(source.frames())

    assert metadata.reported_frame_count == 17
    assert metadata.reported_duration_ms == 680
    assert len(frames) == 1500
    assert frames[-1].ts_ms == 59_960
    assert source.frames_decoded == 1500
    assert source.end_reason == "eof"  # not "ended_early", not a premature stop
    unreliable = [warning for warning in source.warnings if "unreliable" in warning]
    assert len(unreliable) == 1  # warned once, as soon as the count was exceeded
    assert "17" in unreliable[0]


@pytest.mark.parametrize(
    ("reported", "decoded", "reached_end", "expected"),
    [
        (None, 10, True, "not_reported"),
        (17, 1500, True, "exceeded"),
        (17, 20, False, "exceeded"),  # detectable before the end of the file
        (17, 19, False, "not_comparable"),  # within tolerance so far
        (250, 249, True, "consistent"),
        (250, 50, True, "short"),
        (250, 50, False, "not_comparable"),
    ],
)
def test_frame_count_assessment(
    reported: int | None, decoded: int, reached_end: bool, expected: str
) -> None:
    assert assess_frame_count(reported, decoded, reached_end=reached_end) == expected


def test_metadata_check_separates_reported_and_observed() -> None:
    metadata = SourceMetadata(
        camera_id="caviar",
        source_type="file",
        source_label="clip.mpg",
        width=384,
        height=288,
        nominal_fps=25.0,
        reported_frame_count=17,
        reported_duration_ms=680,
    )

    check = check_metadata(
        metadata, frames_decoded=1500, first_ts_ms=0, last_ts_ms=59_961, reached_end=True
    )

    assert check.reported_frame_count == 17
    assert check.reported_duration_ms == 680
    assert check.frames_decoded == 1500
    assert check.decoded_span_ms == 59_961
    assert check.frame_count_status == "exceeded"
    assert "1500" in check.message
    assert "unreliable" in check.message


def test_unreliable_count_is_reported_before_the_end(video_file: Path) -> None:
    capture = FakeCapture(file_frames(100), standard_properties(fps=25.0, count=17.0))

    with recorded(video_file, capture) as source:
        iterator = source.frames()
        for _ in range(20):  # 17 reported + tolerance 2 -> exceeded at frame 20
            next(iterator)
        warnings = list(source.warnings)

    assert any("unreliable" in warning for warning in warnings)


def test_identifiers_are_validated(video_file: Path) -> None:
    with pytest.raises(ValueError, match="camera_id"):
        RecordedVideoSource(video_file, run_id="demo1", camera_id="front door")


# --- Recorded: frames ------------------------------------------------------------------------


def test_frames_in_order_with_timestamps(video_file: Path) -> None:
    capture = FakeCapture(file_frames(4), standard_properties(count=4.0))

    with recorded(video_file, capture) as source:
        frames = list(source.frames())

    assert [frame.frame_index for frame in frames] == [0, 1, 2, 3]
    assert [frame.ts_ms for frame in frames] == [0, 40, 80, 120]
    assert {frame.ts_source for frame in frames} == {"pts"}
    assert (frames[0].width, frames[0].height) == (1280, 720)
    assert frames[0].run_id == "demo1"
    assert source.end_reason == "eof"
    assert capture.released == 1


def test_decoded_size_wins_over_metadata(video_file: Path) -> None:
    capture = FakeCapture([(FakeImage((480, 640, 3)), 0.0)], standard_properties())

    with recorded(video_file, capture) as source:
        frame = next(iter(source.frames()))
        warnings = list(source.warnings)

    assert (frame.width, frame.height) == (640, 480)
    assert any("using decoded size" in warning for warning in warnings)


def test_probe_keeps_the_first_frame(video_file: Path) -> None:
    capture = FakeCapture(file_frames(3), standard_properties())

    with recorded(video_file, capture) as source:
        first = source.probe()
        frames = list(source.frames())

    assert (first.width, first.height) == (1280, 720)
    assert [frame.frame_index for frame in frames] == [0, 1, 2]


def test_early_end_is_reported(video_file: Path) -> None:
    capture = FakeCapture(file_frames(50), standard_properties(count=250.0))

    with recorded(video_file, capture) as source:
        frames = list(source.frames())

    assert len(frames) == 50
    assert source.end_reason == "ended_early"
    assert any("50 of 250" in warning for warning in source.warnings)


def test_small_frame_count_mismatch_is_normal_eof(video_file: Path) -> None:
    capture = FakeCapture(file_frames(249), standard_properties(count=250.0))

    with recorded(video_file, capture) as source:
        list(source.frames())

    assert source.end_reason == "eof"


def test_file_without_frames_is_a_decode_error(video_file: Path) -> None:
    capture = FakeCapture([], standard_properties())

    with recorded(video_file, capture) as source, pytest.raises(VideoDecodeError):
        list(source.frames())


def test_decoder_exception_becomes_decode_error_and_releases(video_file: Path) -> None:
    capture = FakeCapture(file_frames(5), standard_properties(), fail_read_at=2)
    source = recorded(video_file, capture)

    with source, pytest.raises(VideoDecodeError, match="decoding failed"):
        list(source.frames())

    assert capture.released == 1


def test_missing_timestamps_without_fps_fail_clearly(video_file: Path) -> None:
    capture = FakeCapture([(FakeImage(), 0.0), (FakeImage(), None)], standard_properties(fps=None))

    with recorded(video_file, capture) as source, pytest.raises(TimestampError):
        list(source.frames())


def test_close_is_idempotent(video_file: Path) -> None:
    capture = FakeCapture(file_frames(1), standard_properties())
    source = recorded(video_file, capture)
    source.open()

    source.close()
    source.close()

    assert capture.released == 1


def test_frames_are_streamed_not_preloaded(video_file: Path) -> None:
    capture = FakeCapture(file_frames(100), standard_properties())

    with recorded(video_file, capture) as source:
        iterator: Iterator[Any] = source.frames()
        next(iterator)
        next(iterator)

        assert capture.reads == 2


# --- Credentials --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("target", "expected"),
    [
        (0, "webcam:0"),
        ("rtsp://admin:s3cret@10.0.0.5:554/stream1", "rtsp://***@10.0.0.5:554/stream1"),
        ("rtsp://10.0.0.5/live", "rtsp://10.0.0.5/live"),
        ("rtsp://cam.local/live?token=abc", "rtsp://cam.local/live?***"),
        ("/videos/clip.mp4", "/videos/clip.mp4"),
    ],
)
def test_redaction(target: str | int, expected: str) -> None:
    assert redact_source(target) == expected


# --- Live: reconnection ------------------------------------------------------------------------


class CaptureSequence:
    """Factory returning prepared captures in order (the last one repeats)."""

    def __init__(self, captures: list[FakeCapture]) -> None:
        self.captures = captures
        self.calls = 0

    def __call__(self, _target: str | int) -> Capture:
        capture = self.captures[min(self.calls, len(self.captures) - 1)]
        self.calls += 1
        return capture


def test_live_reader_retries_with_bounded_backoff() -> None:
    sleeps: list[float] = []
    factory = CaptureSequence([FakeCapture(opened=False), FakeCapture(opened=False)])
    reader = LiveCaptureReader(
        "rtsp://user:pw@cam/stream",
        capture_factory=factory,
        policy=ReconnectPolicy(max_attempts=3, initial_delay_s=0.5, max_delay_s=1.0),
        sleep=sleeps.append,
    )

    with pytest.raises(LiveSourceUnavailableError) as excinfo:
        reader.connect()

    assert factory.calls == 3
    assert sleeps == [0.5, 1.0]
    assert "pw" not in str(excinfo.value)
    assert "***@cam" in str(excinfo.value)


def test_live_reader_reconnects_after_a_dropped_stream() -> None:
    first = FakeCapture(live_frames(1))  # one frame, then disconnects
    second = FakeCapture(live_frames(2))
    reader = LiveCaptureReader(
        0, capture_factory=CaptureSequence([first, second]), sleep=lambda _seconds: None
    )

    images = [reader.read() for _ in range(3)]

    assert all(image is not None for image in images)
    assert reader.reconnects == 1
    assert first.released == 1


def test_live_reader_stops_on_request() -> None:
    reader = LiveCaptureReader(
        0, capture_factory=CaptureSequence([FakeCapture()]), should_stop=lambda: True
    )

    assert reader.read() is None


def test_reconnect_policy_validation() -> None:
    with pytest.raises(ValueError, match="max_attempts"):
        ReconnectPolicy(max_attempts=0)


# --- Live: bounded buffer ----------------------------------------------------------------------


def test_latest_frame_buffer_keeps_only_the_newest() -> None:
    buffer: LatestFrameBuffer[int] = LatestFrameBuffer()
    buffer.put(1)
    buffer.put(2)
    buffer.put(3)

    assert buffer.get(0) == ("item", 3)
    assert buffer.dropped == 2
    assert buffer.get(0) == ("timeout", None)


def test_latest_frame_buffer_close_and_error() -> None:
    buffer: LatestFrameBuffer[int] = LatestFrameBuffer()
    buffer.put(7)
    buffer.close()

    assert buffer.get(0) == ("item", 7)
    assert buffer.get(0) == ("closed", None)

    failing: LatestFrameBuffer[int] = LatestFrameBuffer()
    failing.close(LiveSourceUnavailableError("camera gone"))
    with pytest.raises(LiveSourceUnavailableError):
        failing.get(0)


# --- Live: source -------------------------------------------------------------------------------


class SteppingClock:
    def __init__(self) -> None:
        self.now_ns = 0

    def __call__(self) -> int:
        self.now_ns += 40_000_000  # every query is 40 ms later
        return self.now_ns


def test_live_source_streams_until_the_camera_is_gone() -> None:
    capture = FakeCapture(live_frames(3), standard_properties(fps=30.0))
    dead = FakeCapture(opened=False)
    source = LiveVideoSource(
        0,
        run_id="live1",
        camera_id="door",
        capture_factory=CaptureSequence([capture, dead]),
        policy=ReconnectPolicy(max_attempts=2, initial_delay_s=0.0, max_delay_s=0.0),
        clock_ns=SteppingClock(),
        sleep=lambda _seconds: None,
    )

    received: list[VideoFrame] = []
    with source, pytest.raises(LiveSourceUnavailableError):
        received.extend(source.frames())  # keeps the frames yielded before the error

    assert received  # newest-frame buffer may drop some, never all
    assert [frame.ts_ms for frame in received] == sorted({frame.ts_ms for frame in received})
    assert {frame.ts_source for frame in received} == {"monotonic"}
    assert source.metadata.source_type == "webcam"
    assert source.metadata.reported_frame_count is None
    assert source.end_reason == "unavailable"


@dataclass
class EndlessCapture(FakeCapture):
    """A camera that never stops delivering frames (1 ms apart)."""

    def read(self) -> tuple[bool, Any]:
        time.sleep(0.001)
        self.reads += 1
        return True, FakeImage()


def test_live_source_stops_when_requested() -> None:
    stop = threading.Event()
    endless = EndlessCapture(properties=standard_properties())
    source = LiveVideoSource(
        "rtsp://u:p@cam/stream",
        run_id="live1",
        camera_id="door",
        capture_factory=CaptureSequence([endless]),
        stop_event=stop,
        sleep=lambda _seconds: None,
    )

    with source:
        for count, _frame in enumerate(source.frames(), start=1):
            if count == 3:
                stop.set()

    assert source.end_reason == "stopped"
    assert source.metadata.source_type == "rtsp"
    assert "p@" not in source.metadata.source_label
    assert endless.released == 1
