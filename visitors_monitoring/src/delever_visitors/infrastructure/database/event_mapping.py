"""Lossless mapping between domain events and `operational_events` rows.

Storage layout (one representation per value, never two):

* promoted columns - the fields shared by event families and used for
  filtering: schema_version, event_id, run_id, camera_id, type, source, ts_ms,
  confidence, track_id, table_id, incident_id;
* `attributes` (JSONB object) - every other field that is set on the event
  (zone_id, state, prev_state, duration_ms, reason, snapshot_path,
  opportunity_count, selection_count).

Writing uses the contract JSON form with unset optionals omitted. Reading
merges columns and attributes and validates the result with the Stage 1
event models, so a row that no longer satisfies the contract raises instead of
producing a partial event. Values are stored exactly as received: no
identifier, timestamp, duration or confidence is recomputed.

This module has no SQLAlchemy dependency and is unit-tested without a database.
"""

from collections.abc import Mapping
from typing import Any, Final

from delever_visitors.domain.events import Event, parse_event

PROMOTED_EVENT_FIELDS: Final = (
    "schema_version",
    "event_id",
    "run_id",
    "camera_id",
    "type",
    "source",
    "ts_ms",
    "confidence",
    "track_id",
    "table_id",
    "incident_id",
)
ATTRIBUTES_COLUMN: Final = "attributes"
EVENT_ROW_COLUMNS: Final = (*PROMOTED_EVENT_FIELDS, ATTRIBUTES_COLUMN)


class StoredEventFormatError(ValueError):
    """A stored row cannot be turned back into a valid event."""


def event_to_row(event: Event) -> dict[str, Any]:
    """Column values for inserting `event`. Database metadata is not included."""
    payload = event.model_dump(mode="json", exclude_none=True)
    row: dict[str, Any] = {name: payload.pop(name, None) for name in PROMOTED_EVENT_FIELDS}
    row[ATTRIBUTES_COLUMN] = payload
    return row


def event_from_row(row: Mapping[Any, Any]) -> Event:
    """Rebuild and validate the domain event stored in `row` (a dict or SQLAlchemy RowMapping)."""
    attributes = row[ATTRIBUTES_COLUMN]
    if not isinstance(attributes, Mapping):
        raise StoredEventFormatError("attributes must be a JSON object")
    repeated = sorted(set(attributes) & set(PROMOTED_EVENT_FIELDS))
    if repeated:
        raise StoredEventFormatError(f"attributes repeat column fields: {', '.join(repeated)}")

    payload: dict[str, Any] = dict(attributes)
    for name in PROMOTED_EVENT_FIELDS:
        value = row[name]
        if value is not None:
            payload[name] = value
    return parse_event(payload)
