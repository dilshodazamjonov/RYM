"""Per-frame observation records: the JSONL contract written by the inference worker.

One record per *processed* frame, including frames with zero detections, so
consumers can tell "nothing detected" from "frame not processed". Records are
high-frequency observations, never business events, and never contain image
data.

    {"schema_version": "1.0", "run_id": "demo1", "camera_id": "door",
     "frame_index": 300, "ts_ms": 12000, "ts_source": "pts",
     "frame_width": 1280, "frame_height": 720,
     "detections": [{"class_label": "person", "confidence": 0.87,
                     "bbox": {"x_min": 0.41, "y_min": 0.22, "x_max": 0.52, "y_max": 0.91},
                     "model_version": "yolo-person@3f2a9c41d0b7"}]}

* `frame_index` is the 0-based index of the frame in decode order of the
  source, not of the processed subset; gaps mean frames were not sampled.
* `ts_ms` is integer run-timeline milliseconds (recording-relative for files,
  monotonic elapsed time for live sources). It never depends on processing or
  playback speed.
* `ts_source` says how `ts_ms` was obtained: `pts` (decoder presentation
  timestamp), `frame_index` (index / nominal FPS), `fallback` (index / FPS
  because the decoder timestamp was missing or not increasing) or `monotonic`
  (live capture clock).
* Boxes are normalised `xyxy` fractions of the original frame size
  (`domain.observations` coordinate convention).

Stage 4 reads records with `parse_frame_record` and converts them with
`to_detection_observations`.
"""

from collections.abc import Sequence
from typing import Annotated, Final, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from delever_visitors.domain.observations import BoundingBox, DetectionObservation
from delever_visitors.domain.primitives import (
    Confidence,
    FrameIndex,
    Identifier,
    Label,
    TimestampMs,
)

FRAME_RECORD_SCHEMA_VERSION: Final = "1.0"

TimestampSource = Literal["pts", "frame_index", "fallback", "monotonic"]
PixelSize = Annotated[int, Field(strict=True, ge=1, le=16_384)]


class FrameDetection(BaseModel):
    """One detection inside a frame record (frame identity lives on the record)."""

    model_config = ConfigDict(frozen=True, extra="forbid", protected_namespaces=())

    class_label: Label
    confidence: Confidence
    bbox: BoundingBox
    model_version: Identifier


class FrameObservationRecord(BaseModel):
    """Everything detected in one processed frame."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: Literal["1.0"] = FRAME_RECORD_SCHEMA_VERSION
    run_id: Identifier
    camera_id: Identifier
    frame_index: FrameIndex
    ts_ms: TimestampMs
    ts_source: TimestampSource
    frame_width: PixelSize
    frame_height: PixelSize
    detections: tuple[FrameDetection, ...] = ()

    @classmethod
    def from_observations(
        cls,
        *,
        run_id: str,
        camera_id: str,
        frame_index: int,
        ts_ms: int,
        ts_source: TimestampSource,
        frame_width: int,
        frame_height: int,
        observations: Sequence[DetectionObservation],
    ) -> Self:
        """Build a record; every observation must belong to this frame."""
        expected = (camera_id, frame_index, ts_ms)
        for observation in observations:
            if (observation.camera_id, observation.frame_id, observation.ts_ms) != expected:
                raise ValueError("observation does not belong to this camera, frame and ts_ms")
        detections = tuple(
            FrameDetection(
                class_label=observation.class_name,
                confidence=observation.confidence,
                bbox=observation.bbox,
                model_version=observation.model_version,
            )
            for observation in observations
        )
        return cls(
            run_id=run_id,
            camera_id=camera_id,
            frame_index=frame_index,
            ts_ms=ts_ms,
            ts_source=ts_source,
            frame_width=frame_width,
            frame_height=frame_height,
            detections=detections,
        )

    @model_validator(mode="after")
    def check_single_model_per_frame(self) -> Self:
        versions = {detection.model_version for detection in self.detections}
        if len(versions) > 1:
            raise ValueError("all detections of one frame must come from one model_version")
        return self

    def to_detection_observations(self) -> list[DetectionObservation]:
        """Expand into the domain observation contract (no track/zone/table yet)."""
        return [
            DetectionObservation(
                camera_id=self.camera_id,
                frame_id=self.frame_index,
                ts_ms=self.ts_ms,
                bbox=detection.bbox,
                class_name=detection.class_label,
                confidence=detection.confidence,
                model_version=detection.model_version,
            )
            for detection in self.detections
        ]


def parse_frame_record(line: str | bytes) -> FrameObservationRecord:
    """Validate one JSONL line of the observation export."""
    return FrameObservationRecord.model_validate_json(line)


def dump_frame_record(record: FrameObservationRecord) -> str:
    """Compact single-line JSON; every field is always written."""
    return record.model_dump_json()
