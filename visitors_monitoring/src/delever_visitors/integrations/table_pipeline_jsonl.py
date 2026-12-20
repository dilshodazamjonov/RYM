"""Adapter for the table pipeline's JSONL event handoff (Otabek, unoccupied_tables/).

Producer format: unoccupied_tables/handoff/INTEGRATION_CONTRACT.md, example
unoccupied_tables/handoff/sample_table_events.jsonl. One compact JSON object per
line, e.g.

    {"run_id":"demo1","event_id":"c_T04_76000_d9e4a33635","ts_ms":76000,
     "camera_id":"hall","type":"cleaning_opened","table_id":"T04",
     "incident_id":"inc_T04_76000_d086020f","duration_ms":60000, ...}

Adapter rules
-------------
1. Each non-blank line is one JSON object. Blank lines are skipped. Files are
   read as UTF-8; a leading BOM (common on Windows) is tolerated.
2. Required producer keys on every record: run_id, event_id, ts_ms, camera_id,
   type, table_id. `type` must be a table event type.
3. Internal metadata is owned by this adapter: `schema_version` is set to the
   current internal schema and `source` to `table_pipeline`. `producer_camera_id`
   is set only by the importer's explicit camera alias. A producer record that
   already carries any of these keys is rejected rather than silently overridden.
4. Every producer value is preserved unchanged: event_id, run_id, camera_id,
   table_id, incident_id, ts_ms, state, prev_state, duration_ms, confidence,
   reason, snapshot_path and the contract 1.1 timing fields departure_ms,
   dirty_since_ms and clear_since_ms. No IDs are generated, no timestamps adjusted, no
   cleaning delay applied or recalculated, and snapshot files are not accessed.
5. Unknown keys, duplicate keys and NaN/Infinity tokens are rejected so contract
   drift surfaces immediately with the offending line number.
6. Event-specific rules come from the internal models in `domain.events`
   (e.g. cleaning_opened requires incident_id and duration_ms).

No persistence happens here; deduplication by (run_id, event_id) is a Stage 2
concern.
"""

import json
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Final

from pydantic import ValidationError

from delever_visitors.core.errors import ExternalEventFormatError
from delever_visitors.domain.events import (
    SCHEMA_VERSION,
    TABLE_EVENT_ADAPTER,
    TABLE_EVENT_TYPES,
    EventSource,
    TableEvent,
)

PRODUCER_REQUIRED_KEYS: Final = ("run_id", "event_id", "ts_ms", "camera_id", "type", "table_id")
ADAPTER_OWNED_KEYS: Final = frozenset(
    {"schema_version", "source", "producer_camera_id", "producer_ts_ms"}
)


def _reject_constant(token: str) -> object:
    raise ValueError(f"non-standard JSON constant {token} is not allowed")


def _reject_duplicate_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    record: dict[str, object] = {}
    for key, value in pairs:
        if key in record:
            raise ValueError(f"duplicate key {key!r}")
        record[key] = value
    return record


def _describe_validation_error(exc: ValidationError) -> str:
    # Inputs are excluded so messages never echo record values.
    parts: list[str] = []
    for error in exc.errors(include_url=False, include_input=False):
        location = ".".join(str(part) for part in error["loc"]) or "<record>"
        parts.append(f"{location}: {error['msg']}")
    return "; ".join(parts)


def parse_table_event_line(
    line: str, *, line_number: int = 1, source_name: str = "<string>"
) -> TableEvent:
    """Convert one producer JSONL line into an internal table event."""

    def fail(detail: str) -> ExternalEventFormatError:
        return ExternalEventFormatError(source_name, line_number, detail)

    try:
        record = json.loads(
            line,
            parse_constant=_reject_constant,
            object_pairs_hook=_reject_duplicate_keys,
        )
    except ValueError as exc:  # json.JSONDecodeError is a ValueError subclass
        raise fail(f"invalid JSON: {exc}") from exc

    if not isinstance(record, dict):
        raise fail("expected a JSON object")

    missing = [key for key in PRODUCER_REQUIRED_KEYS if key not in record]
    if missing:
        raise fail(f"missing required producer field(s): {', '.join(missing)}")

    owned = sorted(ADAPTER_OWNED_KEYS & record.keys())
    if owned:
        raise fail(f"producer must not set adapter-owned field(s): {', '.join(owned)}")

    event_type = record["type"]
    if not isinstance(event_type, str) or event_type not in TABLE_EVENT_TYPES:
        expected = ", ".join(sorted(TABLE_EVENT_TYPES))
        raise fail(f"unsupported event type {event_type!r}; expected one of: {expected}")

    payload = {
        **record,
        "schema_version": SCHEMA_VERSION,
        "source": EventSource.TABLE_PIPELINE.value,
    }
    try:
        return TABLE_EVENT_ADAPTER.validate_python(payload)
    except ValidationError as exc:
        raise fail(_describe_validation_error(exc)) from exc


def iter_table_events(
    lines: Iterable[str], *, source_name: str = "<lines>"
) -> Iterator[TableEvent]:
    """Parse producer lines lazily; line numbers are 1-based and count blank lines."""
    for line_number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        yield parse_table_event_line(line, line_number=line_number, source_name=source_name)


def read_table_events_jsonl(path: Path) -> list[TableEvent]:
    """Read and convert a producer JSONL file. Stops at the first malformed line."""
    with path.open(encoding="utf-8-sig") as handle:
        return list(iter_table_events(handle, source_name=str(path)))
