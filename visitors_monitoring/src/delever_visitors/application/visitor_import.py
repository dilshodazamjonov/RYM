"""Internal importer for Stage 4B's operational visitor events (`events.jsonl`).

Not exposed through the HTTP API: public endpoints never read server file paths.
Used by `python -m delever_visitors.cli.import_visitor_events` and tests.

The file is validated completely by `integrations.visitor_events_jsonl` (which
preserves every producer value) before anything is written, then stored through
`EventIngestionService` as one atomic batch: a repeated import inserts nothing new
and a conflicting record rolls the whole file back.
"""

import asyncio
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession

from delever_visitors.application.event_ingestion import EventIngestionService
from delever_visitors.core.errors import DeleverVisitorsError, RunNotFoundError
from delever_visitors.domain.event_batches import IngestionResult, prepare_event_batch
from delever_visitors.domain.media import RunMedia, RunMediaConflictError
from delever_visitors.domain.runs import NewRun, RunMode, RunUpdate, ensure_run_accepts_events
from delever_visitors.infrastructure.database.repositories import RunRepository
from delever_visitors.infrastructure.database.visitor_stream_repositories import (
    StreamImportInfo,
    VisitorStreamRepository,
    stream_row,
)
from delever_visitors.integrations.visitor_events_jsonl import read_visitor_events_jsonl
from delever_visitors.integrations.visitor_streams_jsonl import VisitorBundle


async def import_visitor_events_jsonl(
    session: AsyncSession, run_id: str, path: Path
) -> IngestionResult:
    """Parse `path` and ingest every record into the existing run `run_id`.

    Raises `ExternalEventFormatError` (nothing stored) for an invalid, partial or
    foreign-run file, and the usual ingestion errors otherwise.
    """
    events = await asyncio.to_thread(read_visitor_events_jsonl, path, expected_run_id=run_id)
    return await EventIngestionService(session).ingest(run_id, events)


# --- Stage 5B.2: events + analytical streams + media in one transaction ------------------


class VisitorStreamConflictError(DeleverVisitorsError):
    """A stream was imported before with different content, or a record conflicts."""

    def __init__(self, run_id: str, camera_id: str, stream: str, detail: str) -> None:
        self.run_id = run_id
        self.camera_id = camera_id
        self.stream = stream
        super().__init__(f"Run {run_id!r} camera {camera_id!r} {stream}: {detail}")


@dataclass(frozen=True, slots=True)
class StreamOutcome:
    received: int
    inserted: int
    status: str  # "inserted" | "unchanged"

    @property
    def duplicates(self) -> int:
        return self.received - self.inserted


@dataclass(frozen=True, slots=True)
class BundleImportResult:
    run_id: str
    camera_id: str
    events: IngestionResult
    streams: dict[str, StreamOutcome]
    missing_streams: tuple[str, ...]
    media: str | None  # "inserted" | "unchanged" | None
    run_duration_ms: int | None

    def summary(self) -> dict[str, object]:
        return {
            "run_id": self.run_id,
            "camera_id": self.camera_id,
            "received": self.events.received,
            "inserted": self.events.inserted,
            "duplicates": self.events.duplicates,
            "streams": {
                name: {
                    "received": o.received,
                    "inserted": o.inserted,
                    "duplicates": o.duplicates,
                    "status": o.status,
                }
                for name, o in self.streams.items()
            },
            "missing_streams": list(self.missing_streams),
            "media": self.media,
            "run_duration_ms": self.run_duration_ms,
        }


async def import_visitor_bundle(
    session: AsyncSession,
    bundle: VisitorBundle,
    *,
    media: RunMedia | None = None,
    create_run: bool = False,
) -> BundleImportResult:
    """Store a validated bundle atomically: everything or nothing.

    * Events go through the existing ingestion rules (dedup, conflict = rollback).
    * A stream already imported with the same SHA-256 is left unchanged; with a
      different SHA-256 it is a conflict (streams are immutable once imported).
    * Media timing is stored once per run and camera. A verified duration sets the
      run's `duration_ms` when it is unset; a different stored duration is a conflict.
    """
    runs = RunRepository(session)
    streams_repo = VisitorStreamRepository(session)
    ingestion = EventIngestionService(session)
    run_id, camera_id = bundle.run_id, bundle.camera_id
    batch = prepare_event_batch(run_id, list(bundle.events))
    verified_duration = media.duration_ms if media is not None and media.duration_verified else None

    async with session.begin():
        if create_run:
            await runs.add(
                NewRun(run_id=run_id, mode=RunMode.RECORDED, duration_ms=verified_duration)
            )
        run = await runs.get(run_id, lock="update")
        if run is None:
            raise RunNotFoundError(run_id)
        ensure_run_accepts_events(run)

        events_result = await ingestion.ingest_prepared(batch)

        outcomes: dict[str, StreamOutcome] = {}
        for name, data in bundle.streams.items():
            prior = await streams_repo.get_import(run_id, camera_id, name)
            if prior is not None and prior.content_sha256 != data.sha256:
                raise VisitorStreamConflictError(
                    run_id, camera_id, name, "already imported with different content"
                )
            rows = [stream_row(record, seq) for record, seq in data.records]
            written = await streams_repo.write_rows(name, rows)
            if written.conflicting_keys:
                raise VisitorStreamConflictError(
                    run_id,
                    camera_id,
                    name,
                    f"{len(written.conflicting_keys)} stored record(s) differ, "
                    f"first key {written.conflicting_keys[0]!r}",
                )
            if prior is None:
                await streams_repo.add_import(
                    StreamImportInfo(
                        run_id=run_id,
                        camera_id=camera_id,
                        stream=name,
                        record_count=len(rows),
                        content_sha256=data.sha256,
                        source_name=data.source_name,
                        provenance=bundle.provenance,
                    )
                )
            outcomes[name] = StreamOutcome(
                received=data.received,
                inserted=written.inserted,
                status="inserted" if prior is None else "unchanged",
            )

        media_status: str | None = None
        duration = run.duration_ms
        if media is not None:
            stored = await streams_repo.get_media(run_id, camera_id)
            if stored is None:
                await streams_repo.add_media(run_id, media)
                media_status = "inserted"
            elif stored != media:
                raise RunMediaConflictError(run_id, camera_id, "media timing differs from stored")
            else:
                media_status = "unchanged"
            if verified_duration is not None:
                if duration is None:
                    await runs.update(run_id, RunUpdate(duration_ms=verified_duration))
                    duration = verified_duration
                elif duration != verified_duration:
                    raise RunMediaConflictError(
                        run_id,
                        camera_id,
                        f"run duration_ms {duration} differs from the verified {verified_duration}",
                    )

    return BundleImportResult(
        run_id=run_id,
        camera_id=camera_id,
        events=events_result,
        streams=outcomes,
        missing_streams=bundle.missing_streams,
        media=media_status,
        run_duration_ms=duration,
    )
