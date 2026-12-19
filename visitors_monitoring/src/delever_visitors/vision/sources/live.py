"""Live sources: local webcams and RTSP cameras.

Threading and frame dropping
----------------------------
A background reader thread decodes frames as fast as the camera delivers
them and keeps only the newest one (`LatestFrameBuffer`, capacity 1). The
consumer always gets the most recent frame; frames it was too slow to take
are dropped and counted. Memory therefore stays bounded however slow
inference is, and latency never accumulates.

Timing
------
Each frame is timestamped by the reader thread when `read()` returns, using a
`MonotonicTimeline` whose origin is fixed when the source first connects.
Reconnecting never resets it. Decoder/network buffering latency before
`read()` returns is not measurable here and is not subtracted. `frame_index`
counts frames received during the run (dropped ones included), so gaps in
processed indices show dropped or skipped frames.

Reconnection
------------
On an open or read failure the capture is released and reopened with
exponential backoff. After `max_attempts` consecutive failures the source
raises `LiveSourceUnavailableError`. RTSP URLs are only ever logged in
redacted form.
"""

import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from types import TracebackType
from typing import Any, Final, Literal, Self

from delever_visitors.core.errors import LiveSourceUnavailableError, VideoDecodeError
from delever_visitors.core.logging_config import get_logger
from delever_visitors.vision.frames import (
    SourceMetadata,
    VideoFrame,
    frame_size,
    require_identifier,
)
from delever_visitors.vision.sources.capture import (
    Capture,
    CaptureFactory,
    CaptureProperty,
    open_opencv_capture,
    redact_source,
)
from delever_visitors.vision.timestamps import MonotonicTimeline, TimingStats, parse_nominal_fps

_logger = get_logger(__name__)

_POLL_INTERVAL_S: Final = 0.25
_JOIN_TIMEOUT_S: Final = 5.0

BufferState = Literal["item", "timeout", "closed"]


@dataclass(frozen=True, slots=True)
class ReconnectPolicy:
    """Bounded exponential backoff between (re)connection attempts."""

    max_attempts: int = 5
    initial_delay_s: float = 0.5
    max_delay_s: float = 8.0

    def __post_init__(self) -> None:
        if self.max_attempts < 1:
            raise ValueError("max_attempts must be at least 1")
        if self.initial_delay_s < 0 or self.max_delay_s < self.initial_delay_s:
            raise ValueError("delays must satisfy 0 <= initial_delay_s <= max_delay_s")

    def delay(self, failures: int) -> float:
        """Wait before the attempt that follows `failures` consecutive failures."""
        return float(min(self.max_delay_s, self.initial_delay_s * 2 ** (failures - 1)))


class LiveCaptureReader:
    """Synchronous capture owner with bounded reconnection (no threads)."""

    def __init__(
        self,
        target: str | int,
        *,
        capture_factory: CaptureFactory = open_opencv_capture,
        policy: ReconnectPolicy | None = None,
        sleep: Callable[[float], None] = time.sleep,
        should_stop: Callable[[], bool] = lambda: False,
    ) -> None:
        self._target = target
        self._label = redact_source(target)
        self._factory = capture_factory
        self._policy = policy or ReconnectPolicy()
        self._sleep = sleep
        self._should_stop = should_stop
        self._capture: Capture | None = None
        self.connections = 0

    @property
    def label(self) -> str:
        return self._label

    @property
    def reconnects(self) -> int:
        return max(0, self.connections - 1)

    def connect(self) -> Capture:
        """Return an open capture, retrying with backoff; raise when attempts run out."""
        failures = 0
        while self._capture is None:
            capture = self._factory(self._target)
            if capture.is_opened():
                self._capture = capture
                self.connections += 1
                if self.connections > 1:
                    _logger.info("Reconnected to %s", self._label)
                break
            capture.release()
            failures = self._failed(failures, "could not be opened")
        return self._capture

    def read(self) -> Any | None:
        """Next decoded image; None if a stop was requested."""
        failures = 0
        while not self._should_stop():
            capture = self.connect() if self._capture is None else self._capture
            try:
                ok, image = capture.read()
            except Exception:  # noqa: BLE001 - treated like a dropped connection
                ok, image = False, None
            if ok and image is not None:
                return image
            self._release()
            failures = self._failed(failures, "stopped delivering frames")
        return None

    def capture_property(self, prop: CaptureProperty) -> float | None:
        return None if self._capture is None else self._capture.get(prop)

    def backend_name(self) -> str | None:
        return None if self._capture is None else self._capture.backend_name()

    def close(self) -> None:
        self._release()

    def _release(self) -> None:
        if self._capture is not None:
            capture, self._capture = self._capture, None
            capture.release()

    def _failed(self, failures: int, reason: str) -> int:
        failures += 1
        if failures >= self._policy.max_attempts:
            raise LiveSourceUnavailableError(
                f"{self._label} {reason}; gave up after {failures} consecutive attempts"
            )
        delay = self._policy.delay(failures)
        _logger.warning("%s %s; retrying in %.1f s", self._label, reason, delay)
        self._sleep(delay)
        return failures


class LatestFrameBuffer[T]:
    """Single-slot hand-off between a producer thread and a consumer.

    `put` replaces an unconsumed item (counted in `dropped`); `get` waits for a
    new item, returns None after `close()` once drained, and re-raises the
    producer's error if it closed with one.
    """

    def __init__(self) -> None:
        self._condition = threading.Condition()
        self._item: T | None = None
        self._has_item = False
        self._closed = False
        self._error: BaseException | None = None
        self.dropped = 0

    def put(self, item: T) -> None:
        with self._condition:
            if self._has_item:
                self.dropped += 1
            self._item, self._has_item = item, True
            self._condition.notify_all()

    def close(self, error: BaseException | None = None) -> None:
        with self._condition:
            if not self._closed:
                self._closed, self._error = True, error
            self._condition.notify_all()

    def get(self, timeout: float | None = None) -> tuple[BufferState, T | None]:
        with self._condition:
            if not self._has_item and not self._closed:
                self._condition.wait(timeout)
            if self._has_item:
                item, self._item, self._has_item = self._item, None, False
                return "item", item
            if self._closed:
                if self._error is not None:
                    raise self._error
                return "closed", None
            return "timeout", None


class LiveVideoSource:
    """Webcam (integer index) or RTSP URL, decoded on a background thread."""

    def __init__(
        self,
        target: str | int,
        *,
        run_id: str,
        camera_id: str,
        capture_factory: CaptureFactory = open_opencv_capture,
        policy: ReconnectPolicy | None = None,
        stop_event: threading.Event | None = None,
        clock_ns: Callable[[], int] = time.monotonic_ns,
        utc_now: Callable[[], datetime] = lambda: datetime.now(UTC),
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._run_id = require_identifier("run_id", run_id)
        self._camera_id = require_identifier("camera_id", camera_id)
        self._source_type: Literal["webcam", "rtsp"] = (
            "webcam" if isinstance(target, int) else "rtsp"
        )
        self._stop = stop_event or threading.Event()
        self._reader = LiveCaptureReader(
            target,
            capture_factory=capture_factory,
            policy=policy,
            sleep=self._interruptible_sleep if sleep is time.sleep else sleep,
            should_stop=self._stop.is_set,
        )
        self._timeline = MonotonicTimeline(clock_ns)
        self._utc_now = utc_now
        self._buffer: LatestFrameBuffer[VideoFrame] = LatestFrameBuffer()
        self._thread: threading.Thread | None = None
        self._metadata: SourceMetadata | None = None
        self.started_at_utc: datetime | None = None
        self.end_reason: Literal["stopped", "unavailable"] | None = None
        self.warnings: list[str] = []

    # --- Lifecycle -------------------------------------------------------------------

    def open(self) -> SourceMetadata:
        """Connect (with retries), start the run timeline and read metadata."""
        if self._metadata is not None:
            return self._metadata
        self._reader.connect()
        self._timeline.start()
        self.started_at_utc = self._utc_now()
        fps = parse_nominal_fps(self._reader.capture_property(CaptureProperty.FPS))
        width = self._reader.capture_property(CaptureProperty.FRAME_WIDTH)
        height = self._reader.capture_property(CaptureProperty.FRAME_HEIGHT)
        self._metadata = SourceMetadata(
            camera_id=self._camera_id,
            source_type=self._source_type,
            source_label=self._reader.label,
            width=int(width) if width and width >= 1 else None,
            height=int(height) if height and height >= 1 else None,
            nominal_fps=float(fps) if fps is not None else None,
            reported_frame_count=None,
            reported_duration_ms=None,
            backend=self._reader.backend_name(),
        )
        return self._metadata

    def close(self) -> None:
        self._stop.set()
        thread, self._thread = self._thread, None
        if thread is not None:
            thread.join(_JOIN_TIMEOUT_S)
            if thread.is_alive():
                _logger.warning("Reader thread for %s did not stop in time", self._reader.label)
                return  # the thread still owns the capture and releases it when it exits
        self._reader.close()

    def __enter__(self) -> Self:
        self.open()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    # --- Properties ------------------------------------------------------------------

    @property
    def metadata(self) -> SourceMetadata:
        return self.open()

    @property
    def timing_stats(self) -> TimingStats:
        return self._timeline.stats

    @property
    def is_live(self) -> bool:
        return True

    @property
    def dropped_frames(self) -> int:
        return self._buffer.dropped

    @property
    def reconnects(self) -> int:
        return self._reader.reconnects

    def request_stop(self) -> None:
        self._stop.set()

    # --- Frames ----------------------------------------------------------------------

    def probe(self) -> VideoFrame:
        """Read one frame synchronously (before `frames()` starts the reader thread)."""
        if self._thread is not None:
            raise VideoDecodeError("probe() must be called before iterating frames")
        self.open()
        image = self._reader.read()
        if image is None:
            raise VideoDecodeError(f"{self._reader.label}: stopped before a frame arrived")
        return self._make_frame(0, image)

    def frames(self) -> Iterator[VideoFrame]:
        """Newest frames until stopped; raises when the camera stays unavailable."""
        self.open()
        if self._thread is None:
            self._thread = threading.Thread(
                target=self._produce, name=f"live-reader-{self._camera_id}", daemon=True
            )
            self._thread.start()
        while True:
            try:
                state, frame = self._buffer.get(_POLL_INTERVAL_S)
            except LiveSourceUnavailableError:
                self.end_reason = "unavailable"
                raise
            if state == "item" and frame is not None:
                yield frame
            elif state == "closed" or self._stop.is_set():
                self.end_reason = self.end_reason or "stopped"
                return

    def _produce(self) -> None:
        index = 0
        try:
            while not self._stop.is_set():
                image = self._reader.read()
                if image is None:
                    break
                self._buffer.put(self._make_frame(index, image))
                index += 1
        except Exception as exc:  # noqa: BLE001 - handed to the consumer thread
            self._buffer.close(exc)
        finally:
            self._buffer.close()
            if self._stop.is_set():
                self._reader.close()

    def _make_frame(self, index: int, image: Any) -> VideoFrame:
        ts_ms = self._timeline.timestamp()
        size = frame_size(image)
        if size is None:
            metadata = self.metadata
            if metadata.width is None or metadata.height is None:
                raise VideoDecodeError(f"{self._reader.label}: frame size is unknown")
            size = (metadata.width, metadata.height)
        return VideoFrame(
            run_id=self._run_id,
            camera_id=self._camera_id,
            frame_index=index,
            ts_ms=ts_ms,
            ts_source="monotonic",
            width=size[0],
            height=size[1],
            image=image,
        )

    def _interruptible_sleep(self, seconds: float) -> None:
        self._stop.wait(seconds)
