import io
import logging
import re
from collections.abc import Iterator

import pytest

from delever_visitors.core.logging_config import HANDLER_NAME, configure_logging, get_logger


@pytest.fixture(autouse=True)
def _restore_root_logger() -> Iterator[None]:
    root = logging.getLogger()
    original_handlers = list(root.handlers)
    original_level = root.level
    yield
    for handler in list(root.handlers):
        if handler not in original_handlers:
            root.removeHandler(handler)
    root.setLevel(original_level)


def test_repeated_configuration_keeps_a_single_handler() -> None:
    configure_logging("INFO", stream=io.StringIO())
    configure_logging("DEBUG", stream=io.StringIO())

    root = logging.getLogger()
    names = [handler.get_name() for handler in root.handlers]
    assert names.count(HANDLER_NAME) == 1
    assert root.level == logging.DEBUG


def test_record_contains_utc_timestamp_module_and_context() -> None:
    stream = io.StringIO()
    configure_logging("INFO", stream=stream)

    get_logger("delever_visitors.test", run_id="demo1", camera_id="hall").info("started")

    line = stream.getvalue().strip()
    pattern = (
        r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z INFO\s+"
        r"delever_visitors\.test \[run_id=demo1 camera_id=hall\] started$"
    )
    assert re.match(pattern, line), line


def test_plain_loggers_get_placeholder_context() -> None:
    stream = io.StringIO()
    configure_logging("INFO", stream=stream)

    logging.getLogger("third_party.module").warning("hello")

    assert "third_party.module [-] hello" in stream.getvalue()


def test_exception_traceback_is_logged() -> None:
    stream = io.StringIO()
    configure_logging("INFO", stream=stream)
    logger = get_logger("delever_visitors.test", run_id="demo1")

    try:
        raise RuntimeError("boom")
    except RuntimeError:
        logger.exception("processing failed")

    output = stream.getvalue()
    assert "processing failed" in output
    assert "Traceback (most recent call last)" in output
    assert "RuntimeError: boom" in output


def test_level_filters_records() -> None:
    stream = io.StringIO()
    configure_logging("WARNING", stream=stream)

    logging.getLogger("delever_visitors.test").info("hidden")

    assert "hidden" not in stream.getvalue()
