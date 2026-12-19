"""HTTP request and response schemas (separate from ORM records and domain models).

Event payloads reuse the versioned Stage 1 contract models (`domain.events`)
directly: they are the authoritative, documented wire format, so the API does
not define a second event schema that could drift from them.
"""

from datetime import datetime
from typing import Any, Final, Literal, Self

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    field_validator,
    model_validator,
)

from delever_visitors.domain.event_batches import IngestionResult
from delever_visitors.domain.events import Event
from delever_visitors.domain.primitives import DurationMs, Identifier
from delever_visitors.domain.runs import (
    AnalysisRun,
    NewRun,
    RunMode,
    RunStatus,
    RunUpdate,
    check_run_metadata,
)

MAX_INGEST_BATCH_SIZE: Final = 1000


class _Request(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --- Errors ---------------------------------------------------------------------------


class ErrorDetail(BaseModel):
    code: str = Field(examples=["run_not_found"])
    message: str
    details: dict[str, Any] | list[dict[str, Any]] | None = None


class ErrorResponse(BaseModel):
    error: ErrorDetail


# --- Health ---------------------------------------------------------------------------


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"
    version: str


class ReadinessResponse(BaseModel):
    status: Literal["ready", "unavailable"]
    database: Literal["ok", "not_configured", "unreachable"]


# --- Runs -----------------------------------------------------------------------------


class RunCreateRequest(_Request):
    run_id: Identifier = Field(examples=["demo1"])
    mode: RunMode
    started_at_utc: AwareDatetime | None = Field(
        default=None, description="UTC wall-clock start of the recording or live session."
    )
    duration_ms: DurationMs | None = Field(
        default=None, description="Run-timeline length in milliseconds, if known."
    )
    metadata: dict[str, JsonValue] = Field(default_factory=dict)

    @field_validator("metadata")
    @classmethod
    def check_metadata(cls, value: dict[str, JsonValue]) -> dict[str, JsonValue]:
        return check_run_metadata(value)

    def to_domain(self) -> NewRun:
        return NewRun(
            run_id=self.run_id,
            mode=self.mode,
            started_at_utc=self.started_at_utc,
            duration_ms=self.duration_ms,
            metadata=self.metadata,
        )


class RunUpdateRequest(_Request):
    """Lifecycle fields to change. Omit a field to keep it; `null` is not accepted."""

    status: RunStatus | None = None
    started_at_utc: AwareDatetime | None = None
    duration_ms: DurationMs | None = None

    @model_validator(mode="after")
    def check_fields(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("provide at least one of: status, started_at_utc, duration_ms")
        nulls = sorted(name for name in self.model_fields_set if getattr(self, name) is None)
        if nulls:
            raise ValueError(f"field(s) cannot be null: {', '.join(nulls)}")
        return self

    def to_domain(self) -> RunUpdate:
        return RunUpdate(
            status=self.status, started_at_utc=self.started_at_utc, duration_ms=self.duration_ms
        )


class RunResponse(BaseModel):
    run_id: str
    mode: RunMode
    status: RunStatus
    started_at_utc: datetime | None
    duration_ms: int | None
    metadata: dict[str, JsonValue]
    created_at: datetime = Field(description="When the backend registered the run (UTC).")
    updated_at: datetime = Field(description="When the backend last changed the run (UTC).")

    @classmethod
    def from_domain(cls, run: AnalysisRun) -> Self:
        return cls(
            run_id=run.run_id,
            mode=run.mode,
            status=run.status,
            started_at_utc=run.started_at_utc,
            duration_ms=run.duration_ms,
            metadata=run.metadata,
            created_at=run.created_at,
            updated_at=run.updated_at,
        )


class RunListResponse(BaseModel):
    items: list[RunResponse]
    next_cursor: str | None = Field(description="Pass as `cursor` for the next page; null at end.")


# --- Events ---------------------------------------------------------------------------


class EventBatchRequest(_Request):
    events: list[Event] = Field(
        min_length=1,
        max_length=MAX_INGEST_BATCH_SIZE,
        description="Normalised events (schema 1.0); each must carry the run_id of the path.",
    )


class IngestionResponse(BaseModel):
    run_id: str
    received: int = Field(description="Events in the request.")
    inserted: int = Field(description="Events stored by this request.")
    duplicates: int = Field(description="Equivalent events that were already stored or repeated.")

    @classmethod
    def from_domain(cls, result: IngestionResult) -> Self:
        return cls(
            run_id=result.run_id,
            received=result.received,
            inserted=result.inserted,
            duplicates=result.duplicates,
        )


class EventListResponse(BaseModel):
    """Events in (ts_ms, event_id) order. Unset optional fields are omitted.

    `next_cursor` is omitted on the last page.
    """

    items: list[Event]
    next_cursor: str | None = None
