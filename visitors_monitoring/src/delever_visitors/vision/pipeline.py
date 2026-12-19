"""Processing pipeline: source -> sampler -> detector -> records -> sinks.

```text
VideoSource.frames()  (decode order, run-timeline ts_ms)
  -> FrameSampler.decide()        PROCESS / SKIP / STOP
  -> Detector.detect()            optional; absent in `validate`
  -> FrameObservationRecord       one per processed frame, also with 0 detections
  -> ObservationSink / annotator  optional
```

Frames are handled one at a time, so memory does not grow with video length.
The pipeline does not open or close the source or sinks (callers own them with
`with` blocks) and does not touch the database. Statistics are updated as it
runs, so they are complete even when an exception escapes `run()`.

Cancellation: set the `cancel` event (checked before each frame) or press
Ctrl+C (KeyboardInterrupt). Both end the run with status `cancelled`.
"""

import math
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any, Literal, Protocol

from delever_visitors.domain.frame_observations import FrameObservationRecord
from delever_visitors.domain.observations import DetectionObservation, Detector
from delever_visitors.vision.frames import VideoFrame
from delever_visitors.vision.sampling import FrameSampler, SampleDecision

PipelineStatus = Literal["running", "completed", "cancelled", "failed"]


class FrameSource(Protocol):
    def frames(self) -> Iterator[VideoFrame]: ...


class RecordSink(Protocol):
    def write(self, record: FrameObservationRecord) -> None: ...


class FrameAnnotator(Protocol):
    def add(self, frame: VideoFrame, record: FrameObservationRecord) -> None: ...


@dataclass
class PipelineStats:
    status: PipelineStatus = "running"
    error: str | None = None
    # True when end_ms or max_frames ended the run before the source ended.
    stopped_by_sampler: bool = False
    frames_decoded: int = 0
    frames_processed: int = 0
    frames_skipped: int = 0
    # Raw person boxes summed over processed frames. One visitor seen in 100
    # frames counts 100 times: this is not a visitor count (that needs tracking).
    detections: int = 0
    frames_with_detections: int = 0
    max_detections_per_frame: int = 0
    first_decoded_ts_ms: int | None = None
    last_decoded_ts_ms: int | None = None
    first_processed_ts_ms: int | None = None
    last_processed_ts_ms: int | None = None
    inference_calls: int = 0
    inference_ms_total: float = 0.0
    inference_ms_min: float | None = None
    inference_ms_max: float | None = None
    wall_time_s: float = 0.0

    @property
    def effective_processing_fps(self) -> float | None:
        """Processed frames per wall-clock second (performance, not video time)."""
        if self.wall_time_s <= 0 or self.frames_processed == 0:
            return None
        return self.frames_processed / self.wall_time_s

    @property
    def inference_ms_mean(self) -> float | None:
        return self.inference_ms_total / self.inference_calls if self.inference_calls else None

    @property
    def frames_without_detections(self) -> int:
        return self.frames_processed - self.frames_with_detections

    @property
    def mean_detections_per_frame(self) -> float | None:
        """Average raw person boxes per processed frame (not visitors)."""
        return self.detections / self.frames_processed if self.frames_processed else None

    @property
    def decode_fps(self) -> float | None:
        """Decoded frames per wall-clock second (decoder throughput on this machine)."""
        if self.wall_time_s <= 0 or self.frames_decoded == 0:
            return None
        return self.frames_decoded / self.wall_time_s

    @property
    def source_covered_ms(self) -> int | None:
        """Span of video time decoded (independent of processing speed)."""
        if self.first_decoded_ts_ms is None or self.last_decoded_ts_ms is None:
            return None
        return self.last_decoded_ts_ms - self.first_decoded_ts_ms

    def record_inference(self, milliseconds: float) -> None:
        if not math.isfinite(milliseconds):
            return
        self.inference_calls += 1
        self.inference_ms_total += milliseconds
        if self.inference_ms_min is None or milliseconds < self.inference_ms_min:
            self.inference_ms_min = milliseconds
        if self.inference_ms_max is None or milliseconds > self.inference_ms_max:
            self.inference_ms_max = milliseconds


class ProcessingPipeline:
    def __init__(
        self,
        *,
        run_id: str,
        source: FrameSource,
        sampler: FrameSampler,
        detector: Detector[Any] | None = None,
        sink: RecordSink | None = None,
        annotator: FrameAnnotator | None = None,
        cancel: threading.Event | None = None,
        clock: Callable[[], float] = time.perf_counter,
        on_frame: Callable[[VideoFrame, SampleDecision], None] | None = None,
    ) -> None:
        self._run_id = run_id
        self._source = source
        self._sampler = sampler
        self._detector = detector
        self._sink = sink
        self._annotator = annotator
        self._cancel = cancel or threading.Event()
        self._clock = clock
        self._on_frame = on_frame
        self.stats = PipelineStats()

    def cancel(self) -> None:
        self._cancel.set()

    def run(self) -> PipelineStats:
        """Process the source until it ends, the sampler stops or a cancel arrives.

        Exceptions from the source, detector or sinks propagate after the
        statistics are marked `failed`.
        """
        stats = self.stats
        started = self._clock()
        try:
            for frame in self._source.frames():
                if self._cancel.is_set():
                    stats.status = "cancelled"
                    break
                stats.frames_decoded += 1
                if stats.first_decoded_ts_ms is None:
                    stats.first_decoded_ts_ms = frame.ts_ms
                stats.last_decoded_ts_ms = frame.ts_ms
                decision = self._sampler.decide(frame.frame_index, frame.ts_ms)
                if self._on_frame is not None:
                    self._on_frame(frame, decision)
                if decision is SampleDecision.STOP:
                    stats.stopped_by_sampler = True
                    break
                if decision is SampleDecision.SKIP:
                    stats.frames_skipped += 1
                    continue
                self._process(frame)
            if stats.status == "running":
                stats.status = "cancelled" if self._cancel.is_set() else "completed"
        except KeyboardInterrupt:
            stats.status = "cancelled"
        except BaseException as exc:
            stats.status = "failed"
            stats.error = f"{type(exc).__name__}: {exc}"
            raise
        finally:
            stats.wall_time_s = max(0.0, self._clock() - started)
        return stats

    def _process(self, frame: VideoFrame) -> None:
        stats = self.stats
        observations: list[DetectionObservation] = []
        if self._detector is not None:
            before = self._clock()
            observations = list(
                self._detector.detect(
                    frame.image,
                    camera_id=frame.camera_id,
                    frame_id=frame.frame_index,
                    ts_ms=frame.ts_ms,
                )
            )
            stats.record_inference((self._clock() - before) * 1000.0)
        record = FrameObservationRecord.from_observations(
            run_id=self._run_id,
            camera_id=frame.camera_id,
            frame_index=frame.frame_index,
            ts_ms=frame.ts_ms,
            ts_source=frame.ts_source,
            frame_width=frame.width,
            frame_height=frame.height,
            observations=observations,
        )
        if self._sink is not None:
            self._sink.write(record)
        if self._annotator is not None:
            self._annotator.add(frame, record)
        count = len(record.detections)
        stats.frames_processed += 1
        stats.detections += count
        if count:
            stats.frames_with_detections += 1
            stats.max_detections_per_frame = max(stats.max_detections_per_frame, count)
        if stats.first_processed_ts_ms is None:
            stats.first_processed_ts_ms = frame.ts_ms
        stats.last_processed_ts_ms = frame.ts_ms
