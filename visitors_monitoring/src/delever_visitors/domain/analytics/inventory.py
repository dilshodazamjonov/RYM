"""Validated table inventory per camera (zone, seats, monitoring settings, geometry).

Table location and seat information comes only from a validated camera
configuration whose `camera_id` matches the events. The table importer stores the
inventory in the run's metadata when the run is created:

    {"camera_inventory": {"hall": {"source": "sample_camera_hall.json",
                                    "tables": [{"table_id": "T01", "zone": "window",
                                                "seat_count": 4, "excluded": false,
                                                "monitor_dirty": true,
                                                "table_outline": [[0.1, 0.2], ...],
                                                "seat_zones": [{"seat_id": "T01_A",
                                                                "polygon": [...]}]}]}}}

Geometry is in normalised image coordinates of that camera (x right, y down, both in
[0, 1], origin top-left), exactly as the producer configured it. Inventories stored
before Stage 8B hold only table_id, zone, seat_count and excluded; they stay valid
and simply have no geometry (`monitor_dirty` then defaults to true).

Nothing is inferred: a table without an inventory entry has no zone or seat count,
and tables that produce events are not assumed to be the whole restaurant.
"""

from collections.abc import Mapping
from typing import Annotated, Final, Self

from pydantic import BaseModel, ConfigDict, Field, Strict, ValidationError, model_validator

from delever_visitors.domain.analytics.models import Diagnostic
from delever_visitors.domain.primitives import Identifier, Label, NormalizedCoordinate

INVENTORY_METADATA_KEY: Final = "camera_inventory"

NormalizedPoint = tuple[NormalizedCoordinate, NormalizedCoordinate]
Polygon = Annotated[tuple[NormalizedPoint, ...], Field(min_length=3, max_length=64)]


class SeatZone(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    seat_id: Identifier
    polygon: Polygon


class InventoryTable(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    table_id: Identifier
    zone: Label | None = None
    seat_count: Annotated[int, Strict(), Field(ge=1, le=100)] | None = None
    excluded: Annotated[bool, Strict()] = False
    # Stage 8B: kept from the producer configuration (absent in older inventories).
    monitor_dirty: Annotated[bool, Strict()] = Field(
        default=True,
        description="False for occupancy-only tables (e.g. a self-serve station); the "
        "producer never opens cleaning incidents for them.",
    )
    table_outline: Polygon | None = None
    seat_zones: tuple[SeatZone, ...] | None = None

    def core(self) -> tuple[str, str | None, int | None, bool]:
        """The fields every inventory version stores (used to compare with older runs)."""
        return (self.table_id, self.zone, self.seat_count, self.excluded)

    @property
    def has_geometry(self) -> bool:
        return self.table_outline is not None


class CameraResolution(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    width: Annotated[int, Strict(), Field(ge=1, le=16384)]
    height: Annotated[int, Strict(), Field(ge=1, le=16384)]


class CameraInventory(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    camera_id: Identifier
    source: Annotated[str, Field(min_length=1, max_length=256)] | None = None
    tables: tuple[InventoryTable, ...]
    # Stage 8B camera metadata from the producer configuration (absent before 8B):
    # the frame size the polygons were drawn on, the clip and the sampling rate.
    clip_id: Identifier | None = None
    resolution: CameraResolution | None = None
    fps_hint: Annotated[float, Field(gt=0, le=1000, allow_inf_nan=False)] | None = None
    sample_fps: Annotated[float, Field(gt=0, le=1000, allow_inf_nan=False)] | None = None

    @model_validator(mode="after")
    def check_unique_tables(self) -> Self:
        ids = [table.table_id for table in self.tables]
        if len(ids) != len(set(ids)):
            raise ValueError("table_id values must be unique within a camera inventory")
        return self

    def compatible_with(self, other: "CameraInventory") -> bool:
        """Same inventory, allowing a pre-8B stored copy that lacks geometry/monitoring.

        Exact equality is required when both carry geometry. When one of them was stored
        before geometry was kept, only the fields both versions store must match, and the
        older copy must not have recorded a non-default monitoring setting.
        """
        if self == other:
            return True
        if self.camera_id != other.camera_id or len(self.tables) != len(other.tables):
            return False
        for name in ("clip_id", "resolution", "fps_hint", "sample_fps"):
            mine_value, theirs_value = getattr(self, name), getattr(other, name)
            if mine_value is not None and theirs_value is not None and mine_value != theirs_value:
                return False
        mine = {table.table_id: table for table in self.tables}
        for theirs in other.tables:
            table = mine.get(theirs.table_id)
            if table is None or table.core() != theirs.core():
                return False
            if table.has_geometry == theirs.has_geometry:
                if table != theirs:
                    return False
            else:
                legacy = table if not table.has_geometry else theirs
                if legacy != InventoryTable(
                    table_id=legacy.table_id,
                    zone=legacy.zone,
                    seat_count=legacy.seat_count,
                    excluded=legacy.excluded,
                ):
                    return False
        return True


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
