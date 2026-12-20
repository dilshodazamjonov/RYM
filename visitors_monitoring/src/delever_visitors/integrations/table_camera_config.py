"""Adapter for the table pipeline's camera configuration (Otabek's format).

Producer format: unoccupied_tables/handoff/INTEGRATION_CONTRACT.md section 1,
example unoccupied_tables/configs/sample_camera_hall.json. Only the inventory
fields are read and validated: `camera_id` and, per table, `table_id`, `zone`,
`seat_count`, `excluded`, `monitor_dirty` and the normalised geometry
(`table_outline`, `seat_zones`). Thresholds stay with the producer; they are
neither copied nor interpreted here.

The result is a `CameraInventory` that the table importer stores in the run's
metadata, which is the only source of table location and seat information for
analytics.
"""

import json
from pathlib import Path
from typing import Final

from pydantic import ValidationError

from delever_visitors.core.errors import ExternalEventFormatError
from delever_visitors.domain.analytics.inventory import CameraInventory, InventoryTable
from delever_visitors.domain.events import SCHEMA_VERSION

INVENTORY_TABLE_FIELDS: Final = (
    "table_id",
    "zone",
    "seat_count",
    "excluded",
    "monitor_dirty",
    "table_outline",
    "seat_zones",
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


def parse_camera_config(text: str, *, source_name: str) -> CameraInventory:
    """Validate a camera configuration document and return its table inventory."""

    def fail(detail: str) -> ExternalEventFormatError:
        return ExternalEventFormatError(source_name, 0, detail)

    try:
        document = json.loads(
            text, parse_constant=_reject_constant, object_pairs_hook=_reject_duplicate_keys
        )
    except ValueError as exc:
        raise fail(f"invalid JSON: {exc}") from exc
    if not isinstance(document, dict):
        raise fail("expected a JSON object")
    version = document.get("schema_version")
    if version is not None and version != SCHEMA_VERSION:
        raise fail(f"unsupported schema_version {version!r}; expected {SCHEMA_VERSION!r}")
    tables = document.get("tables")
    if not isinstance(tables, list):
        raise fail("'tables' must be a list")
    entries = []
    for index, table in enumerate(tables):
        if not isinstance(table, dict):
            raise fail(f"tables[{index}] must be an object")
        try:
            entries.append(
                InventoryTable.model_validate(
                    {key: table[key] for key in INVENTORY_TABLE_FIELDS if key in table}
                )
            )
        except ValidationError as exc:
            raise fail(f"tables[{index}]: {exc.error_count()} validation error(s)") from exc
    try:
        resolution = document.get("resolution")
        return CameraInventory.model_validate(
            {
                "camera_id": document.get("camera_id"),
                "source": Path(source_name).name,
                "tables": tuple(entries),
                "clip_id": document.get("clip_id"),
                "resolution": resolution if isinstance(resolution, dict) else None,
                "fps_hint": document.get("fps_hint"),
                "sample_fps": document.get("sample_fps"),
            }
        )
    except ValidationError as exc:
        details = "; ".join(
            f"{'.'.join(str(p) for p in error['loc']) or '<config>'}: {error['msg']}"
            for error in exc.errors(include_url=False, include_input=False)
        )
        raise fail(details) from exc


def read_camera_config(path: Path) -> CameraInventory:
    return parse_camera_config(path.read_text(encoding="utf-8-sig"), source_name=str(path))
