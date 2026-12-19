"""Validated table inventory per camera (zone, seat count, excluded flag).

Table location and seat information comes only from a validated camera
configuration whose `camera_id` matches the events. The table importer stores the
reduced inventory in the run's metadata when the run is created:

    {"camera_inventory": {"hall": {"source": "sample_camera_hall.json",
                                    "tables": [{"table_id": "T01", "zone": "window",
                                                "seat_count": 4, "excluded": false}]}}}

Nothing is inferred: a table without an inventory entry has no zone or seat count,
and tables that produce events are not assumed to be the whole restaurant.
"""

from collections.abc import Mapping
from typing import Annotated, Final, Self

from pydantic import BaseModel, ConfigDict, Field, Strict, ValidationError, model_validator

from delever_visitors.domain.analytics.models import Diagnostic
from delever_visitors.domain.primitives import Identifier, Label

INVENTORY_METADATA_KEY: Final = "camera_inventory"


class InventoryTable(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    table_id: Identifier
    zone: Label | None = None
    seat_count: Annotated[int, Strict(), Field(ge=1, le=100)] | None = None
    excluded: Annotated[bool, Strict()] = False


class CameraInventory(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    camera_id: Identifier
    source: Annotated[str, Field(min_length=1, max_length=256)] | None = None
    tables: tuple[InventoryTable, ...]

    @model_validator(mode="after")
    def check_unique_tables(self) -> Self:
        ids = [table.table_id for table in self.tables]
        if len(ids) != len(set(ids)):
            raise ValueError("table_id values must be unique within a camera inventory")
        return self


def parse_run_inventory(
    metadata: Mapping[str, object],
) -> tuple[dict[str, CameraInventory], list[Diagnostic]]:
    """Read every camera inventory from run metadata.

    An invalid camera entry is dropped with an `invalid_camera_inventory`
    diagnostic, so its tables fall back to "no zone, no seat count" rather than to
    guessed values.
    """
    raw = metadata.get(INVENTORY_METADATA_KEY)
    if raw is None:
        return {}, []
    if not isinstance(raw, Mapping):
        return {}, [
            Diagnostic(
                code="invalid_camera_inventory",
                detail=f"run metadata '{INVENTORY_METADATA_KEY}' must be an object",
            )
        ]
    inventories: dict[str, CameraInventory] = {}
    diagnostics: list[Diagnostic] = []
    for camera_id in sorted(raw, key=str):
        entry = raw[camera_id]
        try:
            if not isinstance(entry, Mapping):
                raise TypeError("entry must be an object")
            inventory = CameraInventory.model_validate({**entry, "camera_id": camera_id})
        except (ValidationError, TypeError) as exc:
            count = exc.error_count() if isinstance(exc, ValidationError) else 1
            diagnostics.append(
                Diagnostic(
                    code="invalid_camera_inventory",
                    camera_id=str(camera_id),
                    detail=f"camera inventory ignored: {count} validation error(s)",
                )
            )
            continue
        inventories[inventory.camera_id] = inventory
    return inventories, diagnostics
