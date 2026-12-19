"""Recording timing of one camera in a run (Stage 5B.2).

Offset convention
-----------------
`offset_ms` is the run-timeline time at media position 0:

    media_position_ms = ts_ms - offset_ms        (and ts_ms = media_position_ms + offset_ms)

For recordings processed by this project the run timeline *is* the decoder
timeline (`ts_ms = PTS - PTS(first frame)`), so `offset_ms` is 0. A non-zero
offset is never invented: a source that cannot establish it is refused.

Duration
--------
`duration_ms` is the timestamp of the last decoded frame relative to the first
(the decoded span), taken only from a decoder report that read the file to its end
with a frame count consistent with the container. Otherwise it is null
(`duration_verified: false`) and analytics keep the latest-event fallback.
Container metadata alone is never trusted, and the last event never sets it.
`coverage_*` is the processed span of the recording (what analytics observed).
"""

from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, JsonValue, Strict, model_validator

from delever_visitors.core.errors import DeleverVisitorsError
from delever_visitors.domain.primitives import DurationMs, Identifier, TimestampMs


class RunMedia(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    camera_id: Identifier
    media_id: Annotated[str, Field(min_length=1, max_length=256)] = Field(
        description="Recording file name (no directory). Map it to a local media URL client-side."
    )
    duration_ms: DurationMs | None = Field(description="Verified decoded span, or null.")
    duration_verified: bool
    offset_ms: Annotated[int, Strict()] = Field(
        description="Run-timeline ms at media position 0: media_position_ms = ts_ms - offset_ms."
    )
    coverage_start_ms: TimestampMs | None = Field(description="First processed ts_ms.")
    coverage_end_ms: TimestampMs | None = Field(description="Last processed ts_ms.")
    frame_count: Annotated[int, Strict(), Field(ge=1)] | None
    nominal_fps: Annotated[float, Field(gt=0, allow_inf_nan=False)] | None
    source: dict[str, JsonValue] = Field(description="Sanitised provenance (no paths).")

    @model_validator(mode="after")
    def check(self) -> Self:
        if self.duration_verified and self.duration_ms is None:
            raise ValueError("a verified duration needs duration_ms")
        if (self.coverage_start_ms is None) != (self.coverage_end_ms is None):
            raise ValueError("coverage needs both start and end")
        if (
            self.coverage_start_ms is not None
            and self.coverage_end_ms is not None
            and self.coverage_end_ms < self.coverage_start_ms
        ):
            raise ValueError("coverage_end_ms precedes coverage_start_ms")
        if (
            self.duration_ms is not None
            and self.coverage_end_ms is not None
            and self.coverage_end_ms > self.duration_ms
        ):
            raise ValueError("coverage extends beyond the recording duration")
        return self


class RunMediaConflictError(DeleverVisitorsError):
    def __init__(self, run_id: str, camera_id: str, what: str) -> None:
        self.run_id = run_id
        self.camera_id = camera_id
        super().__init__(f"Run {run_id!r} camera {camera_id!r}: {what}")
