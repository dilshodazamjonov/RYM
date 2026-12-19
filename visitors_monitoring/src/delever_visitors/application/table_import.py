"""Internal importer for the table pipeline's JSONL handoff (Otabek's format).

Not exposed through the HTTP API: public endpoints never accept server file
paths. Used by `python -m delever_visitors.cli.import_table_events` and tests.

The file is parsed by the Stage 1 adapter (which preserves every producer
value) and stored through `EventIngestionService` as one atomic batch, so a
repeated import of the same file inserts nothing new.
"""

import asyncio
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession

from delever_visitors.application.event_ingestion import EventIngestionService
from delever_visitors.domain.event_batches import IngestionResult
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
