"""Internal importer for the table pipeline's JSONL handoff (Otabek's format).

Not exposed through the HTTP API: public endpoints never accept server file
paths. Used by `python -m delever_visitors.cli.import_table_events` and tests.

The file is parsed by the Stage 1 adapter (which preserves every producer
value) and stored through `EventIngestionService` as one atomic batch, so a
repeated import of the same file inserts nothing new.
"""

import asyncio
from collections.abc import Sequence
from pathlib import Path

from pydantic import JsonValue
from sqlalchemy.ext.asyncio import AsyncSession

from delever_visitors.application.event_ingestion import EventIngestionService
from delever_visitors.application.runs import RunService
from delever_visitors.core.errors import DeleverVisitorsError, ExternalEventFormatError
from delever_visitors.domain.analytics.inventory import (
    INVENTORY_METADATA_KEY,
    CameraInventory,
    parse_run_inventory,
)
from delever_visitors.domain.event_batches import IngestionResult
from delever_visitors.domain.events import TableEvent
from delever_visitors.integrations.table_pipeline_jsonl import read_table_events_jsonl


async def import_table_events_jsonl(
    session: AsyncSession, run_id: str, path: Path
) -> IngestionResult:
    """Parse `path` and ingest every record into the existing run `run_id`.

    Raises `ExternalEventFormatError` (nothing stored) for a malformed line,
    `EventRunMismatchError` if a record names another run, and the usual
    ingestion errors otherwise.
    """
    # File reading is blocking I/O; keep it off the event loop.
    events = await asyncio.to_thread(read_table_events_jsonl, path)
    return await EventIngestionService(session).ingest(run_id, events)


# --- Camera inventory (Stage 5B.1) ----------------------------------------------------


class RunInventoryMismatchError(DeleverVisitorsError):
    """The run already exists with a different (or no) inventory for a camera."""

    def __init__(self, run_id: str, camera_id: str) -> None:
        self.run_id = run_id
        self.camera_id = camera_id
        super().__init__(
            f"Analysis run {run_id!r} already exists without this inventory for camera "
            f"{camera_id!r}; run metadata cannot change, use a new run_id"
        )


def inventory_metadata(inventories: Sequence[CameraInventory]) -> dict[str, JsonValue]:
    """Run metadata holding the validated inventories (`camera_inventory` key)."""
    cameras = [inventory.camera_id for inventory in inventories]
    if len(cameras) != len(set(cameras)):
        raise ValueError("each camera may have only one configuration")
    entries: dict[str, JsonValue] = {
        inventory.camera_id: inventory.model_dump(
            mode="json", exclude={"camera_id"}, exclude_none=True
        )
        for inventory in inventories
    }
    return {INVENTORY_METADATA_KEY: entries}


def check_inventory_cameras(
    events: Sequence[TableEvent], inventories: Sequence[CameraInventory], source_name: str
) -> None:
    """Every configuration must describe a camera that appears in the event file."""
    cameras = {event.camera_id for event in events}
    for inventory in inventories:
        if inventory.camera_id not in cameras:
            raise ExternalEventFormatError(
                inventory.source or "<camera config>",
                0,
                f"camera_id {inventory.camera_id!r} does not match any camera in {source_name}",
            )


async def ensure_run_inventory(
    session: AsyncSession, run_id: str, inventories: Sequence[CameraInventory]
) -> None:
    """Check that the stored run carries exactly these inventories."""
    run = await RunService(session).get_run(run_id)
    stored, _ = parse_run_inventory(run.metadata)
    for inventory in inventories:
        if stored.get(inventory.camera_id) != inventory:
            raise RunInventoryMismatchError(run_id, inventory.camera_id)
