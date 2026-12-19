"""Import a table-pipeline JSONL file into PostgreSQL.

    python -m delever_visitors.cli.import_table_events FILE --run-id RUN [--create-run]

* FILE is resolved against the current working directory (it is user input,
  not a project resource).
* `--create-run` registers RUN as a `recorded` run first if it does not exist.
* The whole file is one atomic, idempotent batch: importing it again inserts
  nothing and reports every record as a duplicate.

Prints a JSON summary such as
`{"run_id": "demo1", "received": 11, "inserted": 11, "duplicates": 0}` and
exits 0, or prints `error: ...` to stderr and exits 1. Database URLs and
credentials are never printed.
"""

import argparse
import json
import sys
from collections.abc import Sequence
from contextlib import suppress
from pathlib import Path

from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from delever_visitors.application.runs import RunService
from delever_visitors.application.table_import import import_table_events_jsonl
from delever_visitors.core.async_runner import run_async
from delever_visitors.core.errors import DeleverVisitorsError, RunAlreadyExistsError
from delever_visitors.core.logging_config import configure_logging
from delever_visitors.core.settings import Settings, default_env_file, load_settings
from delever_visitors.domain.event_batches import IngestionResult
from delever_visitors.domain.runs import NewRun, RunMode
from delever_visitors.infrastructure.database.engine import Database


async def _import(settings: Settings, path: Path, run_id: str, create_run: bool) -> IngestionResult:
    async with Database.from_settings(settings) as database, database.session() as session:
        if create_run:
            with suppress(RunAlreadyExistsError):
                await RunService(session).create_run(NewRun(run_id=run_id, mode=RunMode.RECORDED))
        return await import_table_events_jsonl(session, run_id, path)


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
    args = parser.parse_args(argv)
    path: Path = args.path.expanduser().resolve()
    run_id: str = args.run_id

    settings = load_settings(env_file=default_env_file())
    configure_logging(settings.log_level)
    try:
        result = run_async(_import(settings, path, run_id, bool(args.create_run)))
    except (DeleverVisitorsError, ValidationError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except SQLAlchemyError as exc:
        # Driver messages may name hosts or users; report the type only.
        print(f"error: database operation failed ({type(exc).__name__})", file=sys.stderr)
        return 1

    summary = {
        "run_id": result.run_id,
        "received": result.received,
        "inserted": result.inserted,
        "duplicates": result.duplicates,
    }
    print(json.dumps(summary))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
