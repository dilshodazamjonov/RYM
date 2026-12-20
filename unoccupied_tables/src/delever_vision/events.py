"""JSONL event models matching the tasks.md integration agreement with Dilshod.

Integration agreement (tasks.md):
- One JSON object per line (JSONL).
- Timestamps in milliseconds from the start of the recording (`ts_ms`).
- Deterministic `run_id` and `event_id` so re-importing a replay skips duplicates.
- Table states: `occupied`, `clear`, `dirty`, `unknown`.
- Cleaning events: `cleaning_opened`, `cleaning_resolved`, `review_needed`
  sharing the same `incident_id` and `table_id`.

Contract 1.1 (handoff/INTEGRATION_CONTRACT.md):
- `cleaning_dismissed` ends an incident when dirty monitoring is switched off. It is
  never a cleaning; earlier versions wrongly emitted `cleaning_resolved` for this.
- Optional timing fields (run-timeline ms, never later than `ts_ms`):
  `arrival_ms` on an occupied `table_state` (start of the seated presence that
  confirmed it), `departure_ms` on a dirty `table_state` after guests left, `dirty_since_ms` on
  every cleaning event, `clear_since_ms` on `cleaning_resolved`.
- `ts_ms` = round(frame_index * 1000 / fps), frame 0 at 0 ms.
"""

from __future__ import annotations

import hashlib
import json
from enum import Enum
from pathlib import Path
from typing import Any, Iterable, Literal

from pydantic import BaseModel, Field


class TableState(str, Enum):
    OCCUPIED = "occupied"
    CLEAR = "clear"
    DIRTY = "dirty"
    UNKNOWN = "unknown"


EventType = Literal[
    "table_state",
    "cleaning_opened",
    "cleaning_resolved",
    "review_needed",
    "cleaning_dismissed",
]

CONTRACT_VERSION = "1.1"

DISMISSAL_REASONS = frozenset({"dirty_monitoring_disabled", "dirty_disabled_by_system"})
"""Reasons meaning "dirty monitoring was switched off" (never "the table was cleaned").
`dirty_disabled_by_system` is the pre-1.1 form, emitted on a cleaning_resolved."""


def make_deterministic_event_id(
    run_id: str,
    camera_id: str,
    table_id: str,
    event_type: str,
    ts_ms: int,
    detail: str = "",
) -> str:
    """Generate a stable, replay-safe event ID for SQLite deduplication."""
    raw = f"{run_id}|{camera_id}|{table_id}|{event_type}|{ts_ms}|{detail}"
    digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:10]
    prefix = "t" if event_type == "table_state" else "c"
    return f"{prefix}_{table_id}_{ts_ms}_{digest}"


def make_deterministic_incident_id(
    run_id: str,
    camera_id: str,
    table_id: str,
    opened_ts_ms: int,
) -> str:
    """Generate a stable incident ID shared by opened/resolved/review_needed events."""
    raw = f"{run_id}|{camera_id}|{table_id}|incident|{opened_ts_ms}"
    digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:8]
    return f"inc_{table_id}_{opened_ts_ms}_{digest}"


class TableEvent(BaseModel):
    """Single JSONL event emitted by Otabek's table pipeline for Dilshod's store."""

    run_id: str
    event_id: str
    ts_ms: int = Field(..., ge=0, description="Milliseconds from start of recording")
    camera_id: str
    type: EventType
    table_id: str
    state: TableState | None = None
    prev_state: TableState | None = None
    incident_id: str | None = None
    duration_ms: int | None = None
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    reason: str | None = None
    snapshot_path: str | None = None
    # Contract 1.1 timing fields (omitted when unknown).
    arrival_ms: int | None = Field(default=None, ge=0)
    departure_ms: int | None = Field(default=None, ge=0)
    dirty_since_ms: int | None = Field(default=None, ge=0)
    clear_since_ms: int | None = Field(default=None, ge=0)

    def to_compact_json(self) -> str:
        payload: dict[str, Any] = self.model_dump(mode="json", exclude_none=True)
        return json.dumps(payload, separators=(",", ":"), ensure_ascii=False)


def write_events_jsonl(events: Iterable[TableEvent], path: str | Path) -> int:
    """Write events as one JSON object per line, deduplicating by event_id."""
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    seen: set[str] = set()
    lines: list[str] = []
    for event in events:
        if event.event_id in seen:
            continue
        seen.add(event.event_id)
        lines.append(event.to_compact_json())
    out.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    return len(lines)


def read_events_jsonl(path: str | Path) -> list[TableEvent]:
    """Load events from a JSONL file."""
    events: list[TableEvent] = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        events.append(TableEvent.model_validate_json(line))
    return events
