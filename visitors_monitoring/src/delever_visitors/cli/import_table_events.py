"""Import a table-pipeline JSONL file into PostgreSQL.

    python -m delever_visitors.cli.import_table_events FILE --run-id RUN [--create-run]
        [--camera-config CONFIG.json ...] [--manifest FILE.manifest.json]
        [--camera-alias PRODUCER_ID=CAMERA_ID ...]

* FILE is resolved against the current working directory (it is user input,
  not a project resource).
* `--create-run` registers RUN as a `recorded` run first if it does not exist.
* `--camera-config` (repeatable; Otabek's camera configuration format) validates
  each camera's table inventory (table_id, zone, seat_count, excluded) and stores
  it in the run's metadata when the run is created. The configuration's
  camera_id must appear in FILE. Run metadata cannot change later, so an existing
  run must already hold exactly this inventory. Analytics read table zones and
  seat counts only from there.
* `--manifest` (producer contract 1.1) names the recording (file name, SHA-256,
  frame count, fps) and the timestamp convention. When the run already holds media
  for the camera (a visitor export of the same recording), a manifest is required
  and must match it; a different recording is refused. A run created here keeps the
  recording identity in its metadata (`table_recordings`).
* `--camera-alias cam_g421=G421` maps a legacy producer camera id to this
  project's camera id; the original id is kept as `producer_camera_id` and event
  ids are unchanged. A known legacy id without an alias is refused.
* `--legacy-opencv-timeline FPS` moves a pre-1.1 file (timestamps from OpenCV
  `CAP_PROP_POS_MSEC`, verified two frames late) onto the frame-index timeline:
  `ts_ms` = round(k * 1000 / fps) for the frame k whose legacy time it is. Each
  original is kept as `producer_ts_ms`; ids are unchanged. A timestamp off that grid
  is refused.
* Joining a run that already holds visitor data for the camera requires verified
  media and the manifest of the same recording. The run then receives the camera's
  inventory and recording identity append-only.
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
from pathlib import Path

from delever_visitors.application.table_import import import_table_run, parse_camera_alias
from delever_visitors.cli._common import run_import
from delever_visitors.core.settings import Settings
from delever_visitors.domain.analytics.inventory import CameraInventory
from delever_visitors.domain.event_batches import IngestionResult
from delever_visitors.infrastructure.database.engine import Database
from delever_visitors.integrations.table_camera_config import read_camera_config
from delever_visitors.integrations.table_pipeline_jsonl import read_table_events_jsonl
from delever_visitors.integrations.table_run_manifest import read_table_run_manifest


async def _import(
    settings: Settings,
    path: Path,
    run_id: str,
    create_run: bool,
    configs: Sequence[Path],
    manifest_path: Path | None,
    aliases: dict[str, str],
    legacy_fps: float | None,
) -> IngestionResult:
    # Validate every input file before the database is touched.
    events = await asyncio.to_thread(read_table_events_jsonl, path)
    inventories: list[CameraInventory] = [
        await asyncio.to_thread(read_camera_config, config) for config in configs
    ]
    manifest = (
        await asyncio.to_thread(read_table_run_manifest, manifest_path)
        if manifest_path is not None
        else None
    )
    async with Database.from_settings(settings) as database, database.session() as session:
        return await import_table_run(
            session,
            run_id,
            events,
            source_name=str(path),
            inventories=inventories,
            manifest=manifest,
            aliases=aliases,
            create_run=create_run,
            legacy_timeline_fps=legacy_fps,
        )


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
    parser.add_argument(
        "--manifest",
        type=Path,
        default=None,
        help="producer run manifest (contract 1.1): recording identity and timestamp "
        "convention; required when the run already holds media for the camera",
    )
    parser.add_argument(
        "--camera-alias",
        action="append",
        default=[],
        metavar="PRODUCER_ID=CAMERA_ID",
        help="map a legacy producer camera id to this project's camera id (e.g. "
        "cam_g421=G421); the original is kept as producer_camera_id; repeatable",
    )
    parser.add_argument(
        "--legacy-opencv-timeline",
        type=float,
        default=None,
        metavar="FPS",
        help="correct a pre-1.1 producer file (OpenCV POS_MSEC, two frames late) onto the "
        "frame-index timeline at this frame rate; originals are kept as producer_ts_ms",
    )
    args = parser.parse_args(argv)
    try:
        aliases = dict(parse_camera_alias(text) for text in args.camera_alias)
    except ValueError as exc:
        parser.error(str(exc))
    path: Path = args.path.expanduser().resolve()
    run_id: str = args.run_id
    create_run = bool(args.create_run)
    configs = [Path(config).expanduser().resolve() for config in args.camera_config]
    manifest = args.manifest.expanduser().resolve() if args.manifest else None
    return run_import(
        lambda settings: _import(
            settings,
            path,
            run_id,
            create_run,
            configs,
            manifest,
            aliases,
            args.legacy_opencv_timeline,
        )
    )


if __name__ == "__main__":
    raise SystemExit(main())
