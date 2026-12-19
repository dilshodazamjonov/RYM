"""Import a completed Stage 4B `events.jsonl` (visitor events) into PostgreSQL.

    python -m delever_visitors.cli.import_visitor_events FILE --run-id RUN [--create-run]
        [--with-streams] [--media-report DECODER_REPORT.json]

* FILE is resolved against the current working directory (user input, not a
  project resource). Only completed outputs are accepted: files in `*.partial`
  directories, next to a non-completed `report.json`, or Stage 4B analytical files
  (`sessions.jsonl`, ...) are refused.
* Every record must carry RUN as its `run_id` (the producer's run identifier is
  preserved, never rewritten), and `schema_version` must be the current version.
* `--create-run` registers RUN as a `recorded` run first if it does not exist.
* The whole file is validated before anything is written and stored as one
  atomic, idempotent batch: importing it again inserts nothing; a record that
  reuses an event_id with different content rolls the whole file back.

Stage 5B.2 (needs Alembic revision 0002):

* `--with-streams` also imports the sibling `sessions.jsonl`, `zone_interactions.jsonl`,
  `queue_samples.jsonl` and `spatial_observations.jsonl` (each optional) with the
  report's sanitised provenance. Events, streams and media are written in one
  transaction; an existing event-only run gains its streams without duplicating
  events, and an identical re-import adds zero rows.
* `--media-report` reads a Stage 3 decoder report (`outputs/reports/<run>/<camera>.json`)
  of the same tracking run. A full, frame-count-consistent decode sets the verified
  run `duration_ms`; the media file name, offset (0) and processed coverage are stored.

Prints a JSON summary such as
`{"run_id": "ve1_g421_cal_final_full", "received": 17, "inserted": 17, "duplicates": 0}`
and exits 0, or prints `error: ...` to stderr and exits 1.
"""

import argparse
import asyncio
from collections.abc import Sequence
from contextlib import suppress
from pathlib import Path

from delever_visitors.application.runs import RunService
from delever_visitors.application.visitor_import import (
    BundleImportResult,
    import_visitor_bundle,
    import_visitor_events_jsonl,
)
from delever_visitors.cli._common import run_import, run_import_bundle
from delever_visitors.core.errors import RunAlreadyExistsError
from delever_visitors.core.settings import Settings
from delever_visitors.domain.event_batches import IngestionResult
from delever_visitors.domain.runs import NewRun, RunMode
from delever_visitors.infrastructure.database.engine import Database
from delever_visitors.integrations.visitor_streams_jsonl import (
    read_media_report,
    read_visitor_bundle,
)


async def _import(settings: Settings, path: Path, run_id: str, create_run: bool) -> IngestionResult:
    async with Database.from_settings(settings) as database, database.session() as session:
        if create_run:
            with suppress(RunAlreadyExistsError):
                await RunService(session).create_run(NewRun(run_id=run_id, mode=RunMode.RECORDED))
        return await import_visitor_events_jsonl(session, run_id, path)


async def _import_bundle(
    settings: Settings,
    path: Path,
    run_id: str,
    create_run: bool,
    media_report: Path | None,
) -> BundleImportResult:
    bundle = await asyncio.to_thread(
        read_visitor_bundle,
        path,
        expected_run_id=run_id,
        project_root=settings.project_root,
    )
    media = None
    if media_report is not None:
        tracking_run = bundle.provenance.get("tracking_run_id")
        media = await asyncio.to_thread(
            read_media_report,
            media_report,
            camera_id=bundle.camera_id,
            expected_report_run_id=tracking_run if isinstance(tracking_run, str) else None,
        )
    async with Database.from_settings(settings) as database, database.session() as session:
        return await import_visitor_bundle(session, bundle, media=media, create_run=create_run)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m delever_visitors.cli.import_visitor_events",
        description="Import a completed Stage 4B events.jsonl into an analysis run.",
    )
    parser.add_argument("path", type=Path, help="Stage 4B events.jsonl")
    parser.add_argument("--run-id", required=True, help="target run (must match the records)")
    parser.add_argument(
        "--create-run", action="store_true", help="register the run (recorded) if missing"
    )
    parser.add_argument(
        "--with-streams",
        action="store_true",
        help="also import sessions, zone stays, queue samples and spatial bins (Stage 5B.2)",
    )
    parser.add_argument(
        "--media-report",
        type=Path,
        default=None,
        help="decoder report of the same tracking run (verified duration, media file name)",
    )
    args = parser.parse_args(argv)
    path: Path = args.path.expanduser().resolve()
    run_id: str = args.run_id
    create_run = bool(args.create_run)
    if not args.with_streams and args.media_report is None:
        return run_import(lambda settings: _import(settings, path, run_id, create_run))
    report: Path | None = (
        args.media_report.expanduser().resolve() if args.media_report is not None else None
    )
    return run_import_bundle(
        lambda settings: _import_bundle(settings, path, run_id, create_run, report)
    )


if __name__ == "__main__":
    raise SystemExit(main())
