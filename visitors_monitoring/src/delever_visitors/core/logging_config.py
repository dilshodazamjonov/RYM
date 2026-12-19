"""Centralised standard-library logging configuration.

Call `configure_logging` once from an entry point (API, worker, CLI); never at
import time. Calling it again replaces this module's handler instead of adding
a duplicate, so tests and reloads stay clean.

Output format (UTC timestamps, module name, optional context identifiers):

    2026-12-19T10:15:02.123Z INFO     delever_visitors.worker [run_id=demo1 camera_id=hall] started

Exceptions logged with `logger.exception(...)` include the traceback.

Privacy: context carries identifiers only (run, camera, track, table, incident).
Never log database URLs, secrets, image data or personal information.
"""

import logging
import sys
import time
from collections.abc import MutableMapping
from typing import Any, Final, TextIO

HANDLER_NAME: Final = "delever_visitors.console"
LOG_FORMAT: Final = "%(asctime)s.%(msecs)03dZ %(levelname)-8s %(name)s [%(context)s] %(message)s"
DATE_FORMAT: Final = "%Y-%m-%dT%H:%M:%S"
_NO_CONTEXT: Final = "-"


class _ContextDefaultFilter(logging.Filter):
    """Guarantee `record.context` exists so records from any logger format cleanly."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.__dict__.setdefault("context", _NO_CONTEXT)
        return True


def configure_logging(level: str | int = "INFO", *, stream: TextIO | None = None) -> None:
    """Install (or replace) the application console handler on the root logger."""
    root = logging.getLogger()
    for existing in list(root.handlers):
        if existing.get_name() == HANDLER_NAME:
            root.removeHandler(existing)
            existing.close()

    formatter = logging.Formatter(LOG_FORMAT, datefmt=DATE_FORMAT)
    formatter.converter = time.gmtime

    handler = logging.StreamHandler(stream if stream is not None else sys.stderr)
    handler.set_name(HANDLER_NAME)
    handler.setFormatter(formatter)
    handler.addFilter(_ContextDefaultFilter())

    root.addHandler(handler)
    root.setLevel(level)


class ContextLogger(logging.LoggerAdapter[logging.Logger]):
    """Logger adapter that renders bound identifiers into the `[context]` field."""

    def process(
        self, msg: Any, kwargs: MutableMapping[str, Any]
    ) -> tuple[Any, MutableMapping[str, Any]]:
        bound = self.extra or {}
        context = " ".join(f"{key}={value}" for key, value in bound.items())
        extra = dict(kwargs.get("extra") or {})
        extra["context"] = context or _NO_CONTEXT
        kwargs["extra"] = extra
        return msg, kwargs


def get_logger(name: str, **context: str | int) -> ContextLogger:
    """Return a logger bound to identifiers such as `run_id` and `camera_id`."""
    return ContextLogger(logging.getLogger(name), context)
