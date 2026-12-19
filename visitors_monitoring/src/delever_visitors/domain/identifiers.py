"""Deterministic identifiers for events produced by this application.

Visitor events
--------------
    v_<track_id>_<ts_ms>_<digest10>

`digest10` is the first 10 hex characters of SHA-1 over the JSON array
`[run_id, camera_id, track_id, event_type, ts_ms, zone_id]`. Consequences:

* the same run processed twice yields identical IDs (replay-safe dedup);
* different tracks crossing at the same instant get different IDs;
* repeated legitimate crossings by one track differ by `ts_ms`
  (and by `zone_id` when two lines fire in the same frame).

The format mirrors the table pipeline's `t_<table>_<ts>_<digest>` convention.
SHA-1 is used only as a stable fingerprint, not for security.
"""

import hashlib
import json

from delever_visitors.domain.events import VisitorEventType


def make_visitor_event_id(
    *,
    run_id: str,
    camera_id: str,
    track_id: str,
    event_type: VisitorEventType,
    ts_ms: int,
    zone_id: str | None = None,
) -> str:
    """Return the deterministic `event_id` for a visitor event."""
    if not (run_id and camera_id and track_id):
        raise ValueError("run_id, camera_id and track_id must be non-empty")
    if ts_ms < 0:
        raise ValueError("ts_ms must be non-negative")
    fingerprint = json.dumps(
        [run_id, camera_id, track_id, event_type, ts_ms, zone_id],
        separators=(",", ":"),
        ensure_ascii=False,
    )
    digest = hashlib.sha1(fingerprint.encode("utf-8"), usedforsecurity=False).hexdigest()[:10]
    return f"v_{track_id}_{ts_ms}_{digest}"
