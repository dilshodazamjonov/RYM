"""Adapter for Stage 4B's operational visitor events (`events.jsonl`).

Producer: `python -m delever_visitors.vision.visitor_events process`, which publishes
`outputs/visitor_events/<run_id>/<camera_id>/events.jsonl` (docs/visitor_events.md).
Unlike the table pipeline's handoff, every line is already a complete internal
event (schema 1.0, `source: visitor_pipeline`), e.g.

    {"schema_version":"1.0","event_id":"v_G421-9_34200_a3e8a0eee7",
     "run_id":"ve1_g421_cal_final_full","camera_id":"G421","ts_ms":34200,
     "source":"visitor_pipeline","track_id":"G421-9","zone_id":"glass_right",
     "type":"entered"}

Adapter rules
-------------
1. One JSON object per non-blank line, UTF-8 (a leading BOM is tolerated).
   Duplicate keys and NaN/Infinity are rejected.
2. Every record must carry `schema_version`, `event_id`, `run_id`, `camera_id`,
   `ts_ms`, `type`, `source` and `track_id`. `schema_version` must be the current
   internal version; anything else is incompatible and rejected, never upgraded.
3. Only the visitor event types (`entered`, `exited`, `cashier_visited`,
   `track_lost`) are accepted. Stage 4B's analytical files (`sessions.jsonl`,
   `crossings.jsonl`, `zone_interactions.jsonl`, `spatial_observations.jsonl`,
   `queue_samples.jsonl`) are not operational events and are refused.
4. All records must name one run, and it must be the expected run when one is
   given. Values are kept exactly: nothing is generated, renamed or shifted.
5. Only completed outputs are read: a file inside a `*.partial` directory, or next
   to a `report.json` whose status is not `completed`, is refused. When the report
   names `run_id`/`camera_id`, every record must match them.

Errors name the file and line (`file:line: detail`) and do not echo record values
other than identifiers.
"""

import json
from collections.abc import Iterable
from pathlib import Path
from typing import Final

from pydantic import TypeAdapter, ValidationError

from delever_visitors.core.errors import ExternalEventFormatError
from delever_visitors.domain.events import SCHEMA_VERSION, VISITOR_EVENT_TYPES, VisitorEvent

VISITOR_EVENT_ADAPTER: Final[TypeAdapter[VisitorEvent]] = TypeAdapter(VisitorEvent)
REQUIRED_KEYS: Final = (
    "schema_version",
    "event_id",
    "run_id",
    "camera_id",
    "ts_ms",
    "type",
    "source",
    "track_id",
)
ANALYTICAL_FILE_NAMES: Final = frozenset(
    {
        "sessions.jsonl",
        "crossings.jsonl",
        "zone_interactions.jsonl",
        "spatial_observations.jsonl",
        "queue_samples.jsonl",
    }
)
REPORT_NAME: Final = "report.json"


def _reject_constant(token: str) -> object:
    raise ValueError(f"non-standard JSON constant {token} is not allowed")


def _reject_duplicate_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    record: dict[str, object] = {}
    for key, value in pairs:
        if key in record:
            raise ValueError(f"duplicate key {key!r}")
        record[key] = value
    return record


def _loads(text: str) -> object:
    return json.loads(
        text, parse_constant=_reject_constant, object_pairs_hook=_reject_duplicate_keys
    )


def _describe(exc: ValidationError) -> str:
    parts = []
    for error in exc.errors(include_url=False, include_input=False):
        location = ".".join(str(part) for part in error["loc"]) or "<record>"
        parts.append(f"{location}: {error['msg']}")
    return "; ".join(parts)


def parse_visitor_event_line(
    line: str, *, line_number: int = 1, source_name: str = "<string>"
) -> VisitorEvent:
    """Validate one `events.jsonl` line as a visitor event (values unchanged)."""

    def fail(detail: str) -> ExternalEventFormatError:
        return ExternalEventFormatError(source_name, line_number, detail)

    try:
        record = _loads(line)
    except ValueError as exc:
        raise fail(f"invalid JSON: {exc}") from exc
    if not isinstance(record, dict):
        raise fail("expected a JSON object")
    missing = [key for key in REQUIRED_KEYS if key not in record]
    if missing:
        raise fail(f"missing required field(s): {', '.join(missing)}")
    if record["schema_version"] != SCHEMA_VERSION:
        raise fail(
            f"incompatible schema_version {record['schema_version']!r}; expected {SCHEMA_VERSION!r}"
        )
    event_type = record["type"]
    if not isinstance(event_type, str) or event_type not in VISITOR_EVENT_TYPES:
        expected = ", ".join(sorted(VISITOR_EVENT_TYPES))
        raise fail(f"unsupported event type {event_type!r}; expected one of: {expected}")
    try:
        return VISITOR_EVENT_ADAPTER.validate_python(record)
    except ValidationError as exc:
        raise fail(_describe(exc)) from exc


def iter_visitor_events(
    lines: Iterable[str],
    *,
    source_name: str = "<lines>",
    expected_run_id: str | None = None,
    expected_camera_id: str | None = None,
) -> list[VisitorEvent]:
    """Parse every line; all records must share one run (the expected one, if given).

    With `expected_camera_id` (from the output's report), every record must also
    name that camera.
    """
    events: list[VisitorEvent] = []
    run_id = expected_run_id
    for line_number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        event = parse_visitor_event_line(line, line_number=line_number, source_name=source_name)
        if run_id is None:
            run_id = event.run_id
        elif event.run_id != run_id:
            what = "the expected run" if expected_run_id is not None else "earlier records"
            raise ExternalEventFormatError(
                source_name,
                line_number,
                f"run_id {event.run_id!r} differs from {what} ({run_id!r}); "
                "one file must hold exactly one run",
            )
        if expected_camera_id is not None and event.camera_id != expected_camera_id:
            raise ExternalEventFormatError(
                source_name,
                line_number,
                f"camera_id {event.camera_id!r} differs from report.json ({expected_camera_id!r})",
            )
        events.append(event)
    return events


def _check_completed_output(path: Path) -> dict[str, object] | None:
    """Refuse partial outputs; return the sibling report when there is one."""
    source = str(path)
    if path.name in ANALYTICAL_FILE_NAMES:
        raise ExternalEventFormatError(
            source,
            0,
            f"{path.name} is a Stage 4B analytical file, not operational events "
            "(import events.jsonl)",
        )
    if path.parent.name.endswith(".partial"):
        raise ExternalEventFormatError(
            source, 0, "file is inside an unfinished (*.partial) output directory"
        )
    report_path = path.parent / REPORT_NAME
    if not report_path.is_file():
        return None
    try:
        report = _loads(report_path.read_text(encoding="utf-8-sig"))
    except ValueError as exc:
        raise ExternalEventFormatError(str(report_path), 0, f"invalid JSON: {exc}") from exc
    if not isinstance(report, dict):
        raise ExternalEventFormatError(str(report_path), 0, "expected a JSON object")
    status = report.get("status")
    if status != "completed":
        raise ExternalEventFormatError(
            str(report_path), 0, f"output status is {status!r}, not 'completed'; not imported"
        )
    return report


def read_visitor_events_jsonl(
    path: Path, *, expected_run_id: str | None = None
) -> list[VisitorEvent]:
    """Read a completed Stage 4B `events.jsonl`. Stops at the first invalid record."""
    report = _check_completed_output(path)
    report_run = report.get("run_id") if report is not None else None
    report_camera = report.get("camera_id") if report is not None else None
    run_id = expected_run_id
    if isinstance(report_run, str):
        if expected_run_id is not None and report_run != expected_run_id:
            raise ExternalEventFormatError(
                str(path),
                0,
                f"report.json names run {report_run!r}, not the requested {expected_run_id!r}",
            )
        run_id = report_run
    with path.open(encoding="utf-8-sig") as handle:
        return iter_visitor_events(
            handle,
            source_name=str(path),
            expected_run_id=run_id,
            expected_camera_id=report_camera if isinstance(report_camera, str) else None,
        )
