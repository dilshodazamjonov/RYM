"""Import a table-pipeline JSONL file into PostgreSQL.

    python -m delever_visitors.cli.import_table_events FILE --run-id RUN [--create-run]
        [--camera-config CONFIG.json ...]

* FILE is resolved against the current working directory (it is user input,
  not a project resource).
* `--create-run` registers RUN as a `recorded` run first if it does not exist.
* `--camera-config` (repeatable; Otabek's camera configuration format) validates
  each camera's table inventory (table_id, zone, seat_count, excluded) and stores
  it in the run's metadata when the run is created. The configuration's
  camera_id must appear in FILE. Run metadata cannot change later, so an existing
  run must already hold exactly this inventory. Analytics read table zones and
  seat counts only from there.
* The whole file is one atomic, idempotent batch: importing it again inserts
  nothing and reports every record as a duplicate.

Prints a JSON summary such as
`{"run_id": "demo1", "received": 11, "inserted": 11, "duplicates": 0}` and
exits 0, or prints `error: ...` to stderr and exits 1. Database URLs and
credentials are never printed.
"""

import argparse
import asyncio
from collections.abc import Sequence
from contextlib import suppress
from pathlib import Path

from delever_visitors.application.event_ingestion import EventIngestionService
from delever_visitors.application.runs import RunService
from delever_visitors.application.table_import import (
    check_inventory_cameras,
    ensure_run_inventory,
    import_table_events_jsonl,
    inventory_metadata,
)
from delever_visitors.cli._common import run_import
from delever_visitors.core.errors import RunAlreadyExistsError
from delever_visitors.core.settings import Settings
from delever_visitors.domain.analytics.inventory import CameraInventory
from delever_visitors.domain.event_batches import IngestionResult
from delever_visitors.domain.runs import NewRun, RunMode
from delever_visitors.infrastructure.database.engine import Database
from delever_visitors.integrations.table_camera_config import read_camera_config
from delever_visitors.integrations.table_pipeline_jsonl import read_table_events_jsonl


async def _import(
    settings: Settings, path: Path, run_id: str, create_run: bool, configs: Sequence[Path]
) -> IngestionResult:
    if not configs:
        async with Database.from_settings(settings) as database, database.session() as session:
            if create_run:
                with suppress(RunAlreadyExistsError):
                    await RunService(session).create_run(
                        NewRun(run_id=run_id, mode=RunMode.RECORDED)
                    )
            return await import_table_events_jsonl(session, run_id, path)

    # With inventories, validate everything before the database is touched.
    events = await asyncio.to_thread(read_table_events_jsonl, path)
    inventories: list[CameraInventory] = [
        await asyncio.to_thread(read_camera_config, config) for config in configs
    ]
    check_inventory_cameras(events, inventories, str(path))
    metadata = inventory_metadata(inventories)
    async with Database.from_settings(settings) as database, database.session() as session:
        if create_run:
            with suppress(RunAlreadyExistsError):
                await RunService(session).create_run(
                    NewRun(run_id=run_id, mode=RunMode.RECORDED, metadata=metadata)
                )
        await ensure_run_inventory(session, run_id, inventories)
        return await EventIngestionService(session).ingest(run_id, events)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m delever_visitors.cli.import_table_events",
        description="Import Otabek's table-pipeline JSONL events into an analysis run.",
    )
    parser.add_argument("path", type=Path, help="JSONL file in the table pipeline format")
    parser.add_argument("--run-id", required=True, help="target analysis run")
    parser.add_argument(
        "--create-run", action="store_true", help="register the run (recorded) if missing"
    )
    parser.add_argument(
        "--camera-config",
        type=Path,
        action="append",
        default=[],
        help="table pipeline camera configuration (zone and seat inventory); repeatable",
    )
    args = parser.parse_args(argv)
    path: Path = args.path.expanduser().resolve()
    run_id: str = args.run_id
    create_run = bool(args.create_run)
    configs = [Path(config).expanduser().resolve() for config in args.camera_config]
    return run_import(lambda settings: _import(settings, path, run_id, create_run, configs))


if __name__ == "__main__":
    raise SystemExit(main())
