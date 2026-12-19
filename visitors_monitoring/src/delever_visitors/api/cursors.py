"""Opaque pagination cursors.

A cursor is a kind prefix plus unpadded base64url JSON of the last position
of the previous page:

    ev1.<base64url({"ts": <ts_ms>, "id": <event_id>})>
    run1.<base64url({"at": <created_at ISO 8601>, "id": <run_id>})>

Cursors are not signed: they hold no secrets, and a forged cursor can only
select a different position in data the caller may already read. Anything
malformed raises `InvalidCursorError`.
"""

import base64
import json
from datetime import datetime
from typing import Any, Final

from delever_visitors.core.errors import InvalidCursorError, InvalidQueryError
from delever_visitors.domain.queries import EventPosition, RunPosition

MAX_CURSOR_LENGTH: Final = 1024
_EVENT_PREFIX: Final = "ev1."
_RUN_PREFIX: Final = "run1."


def _encode(prefix: str, payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return prefix + base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _decode(cursor: str, prefix: str, keys: frozenset[str]) -> dict[str, Any]:
    if len(cursor) > MAX_CURSOR_LENGTH or not cursor.startswith(prefix):
        raise InvalidCursorError("invalid cursor")
    body = cursor[len(prefix) :]
    try:
        raw = base64.b64decode(body + "=" * (-len(body) % 4), altchars=b"-_", validate=True)
        payload = json.loads(raw.decode("utf-8"))
    except ValueError:  # binascii.Error, UnicodeDecodeError and JSONDecodeError
        raise InvalidCursorError("invalid cursor") from None
    if not isinstance(payload, dict) or set(payload) != keys:
        raise InvalidCursorError("invalid cursor")
    return payload


def encode_event_cursor(position: EventPosition) -> str:
    return _encode(_EVENT_PREFIX, {"ts": position.ts_ms, "id": position.event_id})


def decode_event_cursor(cursor: str) -> EventPosition:
    payload = _decode(cursor, _EVENT_PREFIX, frozenset({"ts", "id"}))
    ts_ms, event_id = payload["ts"], payload["id"]
    if isinstance(ts_ms, bool) or not isinstance(ts_ms, int) or not isinstance(event_id, str):
        raise InvalidCursorError("invalid cursor")
    try:
        return EventPosition(ts_ms=ts_ms, event_id=event_id)
    except InvalidQueryError:
        raise InvalidCursorError("invalid cursor") from None


def encode_run_cursor(position: RunPosition) -> str:
    return _encode(_RUN_PREFIX, {"at": position.created_at.isoformat(), "id": position.run_id})


def decode_run_cursor(cursor: str) -> RunPosition:
    payload = _decode(cursor, _RUN_PREFIX, frozenset({"at", "id"}))
    created_at, run_id = payload["at"], payload["id"]
    if not isinstance(created_at, str) or not isinstance(run_id, str):
        raise InvalidCursorError("invalid cursor")
    try:
        return RunPosition(created_at=datetime.fromisoformat(created_at), run_id=run_id)
    except ValueError:  # includes InvalidQueryError
        raise InvalidCursorError("invalid cursor") from None
