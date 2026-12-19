"""Analysis runs: one processed recording or one live monitoring session.

A run groups the events of every camera that took part in it. Its lifecycle:

    created --> running --> completed
       |           |------> failed
       |           |------> cancelled
       |---------------------> completed | failed | cancelled

* `completed`, `failed` and `cancelled` are terminal: nothing about the run
  changes afterwards. Repeating the current status (or values the run already
  has) is a no-op, so retried updates are safe.
* `created -> completed` is allowed so a pre-recorded JSONL import can be
  closed without a processing phase.
* Events may be ingested only while the run is `created` or `running`.

Time fields
-----------
* `started_at_utc` - optional UTC wall-clock start of the recording or live
  session. Event wall time is `started_at_utc + ts_ms`; it is never stored per
  event.
* `duration_ms` - optional run-timeline length (video length, or elapsed live
  time when the session ended). Informational only; never used to derive
  operational durations.
* `created_at` / `updated_at` - database bookkeeping times. They describe when
  the backend stored the record, not when anything happened in the video.
"""

import json
from collections.abc import Mapping
from datetime import UTC, datetime
from enum import StrEnum
from types import MappingProxyType
from typing import Final

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, JsonValue, field_validator

from delever_visitors.core.errors import InvalidRunTransitionError, RunNotWritableError
from delever_visitors.domain.primitives import DurationMs, Identifier

MAX_RUN_METADATA_BYTES: Final = 16_384

RunMetadata = dict[str, JsonValue]


class RunMode(StrEnum):
    RECORDED = "recorded"
    LIVE = "live"


class RunStatus(StrEnum):
    CREATED = "created"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


TERMINAL_RUN_STATUSES: Final[frozenset[RunStatus]] = frozenset(
    {RunStatus.COMPLETED, RunStatus.FAILED, RunStatus.CANCELLED}
)
INGESTIBLE_RUN_STATUSES: Final[frozenset[RunStatus]] = frozenset(
    {RunStatus.CREATED, RunStatus.RUNNING}
)
ALLOWED_RUN_TRANSITIONS: Final[Mapping[RunStatus, frozenset[RunStatus]]] = MappingProxyType(
    {
        RunStatus.CREATED: frozenset(
            {RunStatus.RUNNING, RunStatus.COMPLETED, RunStatus.FAILED, RunStatus.CANCELLED}
        ),
        RunStatus.RUNNING: frozenset({RunStatus.COMPLETED, RunStatus.FAILED, RunStatus.CANCELLED}),
        RunStatus.COMPLETED: frozenset(),
        RunStatus.FAILED: frozenset(),
        RunStatus.CANCELLED: frozenset(),
    }
)


def _as_utc(value: datetime | None) -> datetime | None:
    return None if value is None else value.astimezone(UTC)


def check_run_metadata(value: RunMetadata) -> RunMetadata:
    """Bound the size of free-form run metadata (raises ValueError when too large)."""
    encoded = json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    if len(encoded) > MAX_RUN_METADATA_BYTES:
        raise ValueError(f"metadata must serialise to at most {MAX_RUN_METADATA_BYTES} bytes")
    return value


class NewRun(BaseModel):
    """Everything needed to register a run. New runs always start as `created`."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    run_id: Identifier
    mode: RunMode
    started_at_utc: AwareDatetime | None = None
    duration_ms: DurationMs | None = None
    metadata: RunMetadata = Field(default_factory=dict)

    @field_validator("started_at_utc")
    @classmethod
    def normalise_start(cls, value: datetime | None) -> datetime | None:
        return _as_utc(value)

    @field_validator("metadata")
    @classmethod
    def check_metadata_size(cls, value: RunMetadata) -> RunMetadata:
        return check_run_metadata(value)


class AnalysisRun(NewRun):
    """A registered run as stored by the backend."""

    status: RunStatus
    created_at: AwareDatetime
    updated_at: AwareDatetime

    @field_validator("created_at", "updated_at")
    @classmethod
    def normalise_bookkeeping(cls, value: datetime) -> datetime:
        return value.astimezone(UTC)

    @property
    def is_terminal(self) -> bool:
        return self.status in TERMINAL_RUN_STATUSES


class RunUpdate(BaseModel):
    """Lifecycle changes; `None` means "leave unchanged". `mode` and `metadata` are fixed."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    status: RunStatus | None = None
    started_at_utc: AwareDatetime | None = None
    duration_ms: DurationMs | None = None

    @field_validator("started_at_utc")
    @classmethod
    def normalise_start(cls, value: datetime | None) -> datetime | None:
        return _as_utc(value)

    @property
    def is_empty(self) -> bool:
        return self.status is None and self.started_at_utc is None and self.duration_ms is None


def plan_run_update(run: AnalysisRun, update: RunUpdate) -> RunUpdate:
    """Validate `update` against `run` and return only the fields that change.

    Raises `InvalidRunTransitionError` for a disallowed status change or for
    any change to a run in a terminal status. An update that changes nothing
    returns an empty `RunUpdate` (idempotent retry).
    """
    status = update.status if update.status is not None and update.status != run.status else None
    started = (
        update.started_at_utc
        if update.started_at_utc is not None and update.started_at_utc != run.started_at_utc
        else None
    )
    duration = (
        update.duration_ms
        if update.duration_ms is not None and update.duration_ms != run.duration_ms
        else None
    )

    if status is not None and status not in ALLOWED_RUN_TRANSITIONS[run.status]:
        raise InvalidRunTransitionError(
            run.run_id,
            run.status.value,
            status.value,
            f"status cannot change from {run.status.value} to {status.value}",
        )
    if run.is_terminal and (started is not None or duration is not None):
        raise InvalidRunTransitionError(
            run.run_id,
            run.status.value,
            None,
            f"run is {run.status.value}; its fields can no longer change",
        )
    return RunUpdate(status=status, started_at_utc=started, duration_ms=duration)


def ensure_run_accepts_events(run: AnalysisRun) -> None:
    """Raise `RunNotWritableError` unless events may be added to `run`."""
    if run.status not in INGESTIBLE_RUN_STATUSES:
        raise RunNotWritableError(run.run_id, run.status.value)
