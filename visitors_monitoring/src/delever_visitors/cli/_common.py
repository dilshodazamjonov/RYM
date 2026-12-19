"""Shared plumbing for the JSONL import commands (settings, error reporting, summary)."""

import json
import sys
from collections.abc import Callable, Coroutine
from typing import Any, Protocol

from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from delever_visitors.core.async_runner import run_async
from delever_visitors.core.errors import DeleverVisitorsError
from delever_visitors.core.logging_config import configure_logging
from delever_visitors.core.settings import Settings, default_env_file, load_settings
from delever_visitors.domain.event_batches import IngestionResult


def run_import(
    make_import: Callable[[Settings], Coroutine[Any, Any, IngestionResult]],
) -> int:
    """Run one import, print a JSON summary (exit 0) or `error: ...` (exit 1)."""
    settings = load_settings(env_file=default_env_file())
    configure_logging(settings.log_level)
    try:
        result = run_async(make_import(settings))
    except (DeleverVisitorsError, ValidationError, OSError, ValueError) as exc:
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


class _Summarised(Protocol):
    def summary(self) -> dict[str, object]: ...


def run_import_bundle(
    make_import: Callable[[Settings], Coroutine[Any, Any, _Summarised]],
) -> int:
    """Like `run_import`, for results that provide their own JSON summary."""
    settings = load_settings(env_file=default_env_file())
    configure_logging(settings.log_level)
    try:
        result = run_async(make_import(settings))
    except (DeleverVisitorsError, ValidationError, OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except SQLAlchemyError as exc:
        print(f"error: database operation failed ({type(exc).__name__})", file=sys.stderr)
        return 1
    print(json.dumps(result.summary()))
    return 0
