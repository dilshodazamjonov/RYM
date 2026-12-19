"""Opaque pagination cursors."""

import base64
import json
from datetime import UTC, datetime, timedelta, timezone

import pytest

from delever_visitors.api.cursors import (
    MAX_CURSOR_LENGTH,
    decode_event_cursor,
    decode_run_cursor,
    encode_event_cursor,
    encode_run_cursor,
)
from delever_visitors.core.errors import InvalidCursorError, InvalidQueryError
from delever_visitors.domain.queries import EventPosition, RunPosition


def forge(prefix: str, payload: object) -> str:
    raw = json.dumps(payload).encode("utf-8")
    return prefix + base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def test_event_cursor_round_trip() -> None:
    position = EventPosition(ts_ms=119_000, event_id="c_T04_119000_9e37072bf1")

    cursor = encode_event_cursor(position)

    assert cursor.startswith("ev1.")
    assert "=" not in cursor
    assert decode_event_cursor(cursor) == position


def test_event_cursor_keeps_unicode_identifiers() -> None:
    position = EventPosition(ts_ms=0, event_id="t_stol_\u0441\u0442\u043e\u043b")

    assert decode_event_cursor(encode_event_cursor(position)) == position


def test_run_cursor_round_trip() -> None:
    tashkent = timezone(timedelta(hours=5))
    position = RunPosition(
        created_at=datetime(2026, 12, 19, 9, 30, 15, 123456, tzinfo=tashkent), run_id="demo1"
    )

    decoded = decode_run_cursor(encode_run_cursor(position))

    assert decoded == position
    assert decoded.created_at.astimezone(UTC) == position.created_at.astimezone(UTC)


@pytest.mark.parametrize(
    "cursor",
    [
        "",
        "ev1.",
        "ev1.!!!not-base64!!!",
        "ev1." + base64.urlsafe_b64encode(b"not json").decode("ascii"),
        forge("ev1.", [1, 2]),
        forge("ev1.", {"ts": 1}),
        forge("ev1.", {"ts": 1, "id": "a", "extra": 0}),
        forge("ev1.", {"ts": True, "id": "a"}),
        forge("ev1.", {"ts": -1, "id": "a"}),
        forge("ev1.", {"ts": 1.5, "id": "a"}),
        forge("ev1.", {"ts": "1", "id": "a"}),
        forge("ev1.", {"ts": 1, "id": ""}),
        forge("ev1.", {"ts": 1, "id": "has space"}),
        forge("run1.", {"at": "2026-12-19T09:00:00+00:00", "id": "demo1"}),
        "ev1." + "A" * MAX_CURSOR_LENGTH,
    ],
)
def test_invalid_event_cursors(cursor: str) -> None:
    with pytest.raises(InvalidCursorError):
        decode_event_cursor(cursor)


@pytest.mark.parametrize(
    "cursor",
    [
        forge("run1.", {"at": "2026-12-19T09:00:00", "id": "demo1"}),  # naive time
        forge("run1.", {"at": "yesterday", "id": "demo1"}),
        forge("run1.", {"at": 0, "id": "demo1"}),
        forge("ev1.", {"ts": 1, "id": "a"}),
    ],
)
def test_invalid_run_cursors(cursor: str) -> None:
    with pytest.raises(InvalidCursorError):
        decode_run_cursor(cursor)


def test_cursor_errors_are_query_errors() -> None:
    assert issubclass(InvalidCursorError, InvalidQueryError)
