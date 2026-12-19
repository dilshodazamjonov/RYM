"""Read a completed Stage 4B output directory as one importable bundle (Stage 5B.2).

    outputs/visitor_events/<run_id>/<camera_id>/
        events.jsonl                 operational events (integrations.visitor_events_jsonl)
        sessions.jsonl               optional streams persisted by the backend
        zone_interactions.jsonl
        queue_samples.jsonl
        spatial_observations.jsonl
        report.json                  status must be "completed"; provenance and coverage

Rules
-----
* Everything is validated in memory before the database is touched; the first
  problem raises `ExternalEventFormatError` naming `file:line`.
* Records must carry the run and camera of `report.json` (and the requested run).
* Keys are the producer's stable identifiers: `session_id`, `interaction_id`,
  `(zone_id, ts_ms)` and `(track_id, bin_start_ts_ms)`. An identical repeated line
  is ignored; the same key with different content is rejected.
* Bounds: times within the processed coverage from the report when it is known;
  spatial `weight_ms <= bin length + max_weight_ms`.
* References: zone stays must name a session of `sessions.jsonl`; spatial bins name
  one or null. They are checked when `sessions.jsonl` is part of the bundle.
* A missing optional stream is simply absent; only metrics that need it become
  unavailable. Provenance keeps relative configuration paths, never absolute ones.
"""

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from pydantic import ValidationError

from delever_visitors.core.errors import ExternalEventFormatError
from delever_visitors.domain.events import VisitorEvent
from delever_visitors.domain.media import RunMedia
from delever_visitors.domain.visitor_records import (
    STREAM_FILES,
    STREAM_MODELS,
    QueueSample,
    SpatialBin,
    VisitorRecord,
    VisitorSession,
    ZoneStay,
    record_key,
)
from delever_visitors.integrations.visitor_events_jsonl import read_visitor_events_jsonl

MAX_PROVENANCE_BYTES: Final = 12_000


def _loads(text: str) -> object:
    def reject_constant(token: str) -> object:
        raise ValueError(f"non-standard JSON constant {token} is not allowed")

    def reject_duplicates(pairs: list[tuple[str, object]]) -> dict[str, object]:
        record: dict[str, object] = {}
        for key, value in pairs:
            if key in record:
                raise ValueError(f"duplicate key {key!r}")
            record[key] = value
        return record

    return json.loads(text, parse_constant=reject_constant, object_pairs_hook=reject_duplicates)


@dataclass(frozen=True, slots=True)
class StreamData:
    """Records keyed by `record_key(...) + (seq,)`; `seq` numbers repeated keys in file order."""

    name: str
    records: tuple[tuple[VisitorRecord, int], ...]
    received: int
    sha256: str
    source_name: str


@dataclass(frozen=True, slots=True)
class VisitorBundle:
    run_id: str
    camera_id: str
    events: tuple[VisitorEvent, ...]
    streams: dict[str, StreamData]
    provenance: dict[str, Any]
    missing_streams: tuple[str, ...] = field(default_factory=tuple)


def _relative(path_text: object, project_root: Path) -> str | None:
    if not isinstance(path_text, str) or not path_text:
        return None
    path = Path(path_text)
    try:
        return path.resolve().relative_to(project_root.resolve()).as_posix()
    except ValueError:
        return path.name


def _get(mapping: object, *keys: str) -> Any:
    for key in keys:
        if not isinstance(mapping, dict):
            return None
        mapping = mapping.get(key)
    return mapping


def build_provenance(report: dict[str, Any], project_root: Path) -> dict[str, Any]:
    """Sanitised, bounded provenance of a Stage 4B output (no absolute paths)."""
    config = report.get("effective_config") or {}
    stitching = report.get("stitching")
    provenance: dict[str, Any] = {
        "producer": "stage_4b_visitor_events",
        "report_schema_version": report.get("schema_version"),
        "export_run_id": report.get("run_id"),
        "camera_id": report.get("camera_id"),
        "config": _relative(_get(report, "input", "config_path"), project_root),
        "config_status": _get(report, "input", "config_status"),
        "geometry_source": _get(report, "input", "geometry_source"),
        "tracking_run_id": _get(report, "input", "tracking_run_id"),
        "tracks_sha256": _get(report, "input", "tracks_sha256"),
        "thresholds": config.get("thresholds") if isinstance(config, dict) else None,
        "zones": [
            {k: zone.get(k) for k in ("zone_id", "kind", "min_dwell_ms")}
            for zone in (config.get("zones") or [] if isinstance(config, dict) else [])
            if isinstance(zone, dict)
        ],
        "counting_gates": _get(report, "counts", "counting_gates"),
        "processing": {
            key: _get(report, "diagnostics", "processing", key)
            for key in ("first_ts_ms", "last_ts_ms", "max_record_gap_ms")
        },
        "stitching": (
            {"summary": stitching.get("summary"), "journeys": stitching.get("journeys")}
            if isinstance(stitching, dict)
            else None
        ),
        "warnings": report.get("warnings"),
    }
    encoded = json.dumps(provenance, separators=(",", ":"))
    if len(encoded.encode("utf-8")) > MAX_PROVENANCE_BYTES and provenance["stitching"]:
        provenance["stitching"] = {"summary": stitching.get("summary"), "journeys": "omitted"}  # type: ignore[union-attr]
    return provenance


def _read_report(directory: Path) -> dict[str, Any]:
    path = directory / "report.json"
    if not path.is_file():
        raise ExternalEventFormatError(str(path), 0, "report.json is required to import streams")
    try:
        report = _loads(path.read_text(encoding="utf-8-sig"))
    except ValueError as exc:
        raise ExternalEventFormatError(str(path), 0, f"invalid JSON: {exc}") from exc
    if not isinstance(report, dict) or report.get("status") != "completed":
        raise ExternalEventFormatError(str(path), 0, "output is not a completed Stage 4B export")
    return report


def _read_stream(
    path: Path, name: str, run_id: str, camera_id: str, bounds: "_Bounds"
) -> StreamData:
    model = STREAM_MODELS[name]
    raw = path.read_bytes()
    text = raw.decode("utf-8-sig")
    by_key: dict[tuple[str | int, ...], tuple[VisitorRecord, int, int]] = {}
    occurrences: dict[tuple[str | int, ...], int] = {}
    received = 0
    for line_number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        received += 1

        def fail(detail: str, ln: int = line_number) -> ExternalEventFormatError:
            return ExternalEventFormatError(str(path), ln, detail)

        try:
            record = model.model_validate(_loads(line))
        except ValueError as exc:  # includes ValidationError and JSON errors
            if isinstance(exc, ValidationError):
                detail = "; ".join(
                    f"{'.'.join(str(p) for p in e['loc']) or '<record>'}: {e['msg']}"
                    for e in exc.errors(include_url=False, include_input=False)
                )
                raise fail(detail) from exc
            raise fail(f"invalid record: {exc}") from exc
        if (record.run_id, record.camera_id) != (run_id, camera_id):
            raise fail(
                f"record names run {record.run_id!r} camera {record.camera_id!r}; "
                f"expected {run_id!r} {camera_id!r}"
            )
        bounds.check(record, fail)
        key = record_key(name, record)
        if isinstance(record, QueueSample):
            # Same zone and instant may legitimately repeat (forced final sample).
            seq = occurrences.get(key, 0)
            occurrences[key] = seq + 1
            by_key[(*key, seq)] = (record, line_number, seq)
            continue
        previous = by_key.get(key)
        if previous is not None:
            if previous[0] != record:
                raise fail(f"key {key!r} repeats line {previous[1]} with different content")
            continue
        by_key[key] = (record, line_number, 0)
    return StreamData(
        name=name,
        records=tuple((record, seq) for record, _, seq in by_key.values()),
        received=received,
        sha256=hashlib.sha256(raw).hexdigest(),
        source_name=path.name,
    )


@dataclass(frozen=True, slots=True)
class _Bounds:
    coverage_end_ms: int | None
    max_weight_ms: int | None

    def check(self, record: VisitorRecord, fail: Any) -> None:
        end = self.coverage_end_ms
        match record:
            case VisitorSession():
                latest = record.last_observed_ts_ms
            case ZoneStay():
                latest = record.end_ts_ms
            case SpatialBin():
                latest = record.bin_start_ts_ms
                bin_len = record.bin_end_ts_ms - record.bin_start_ts_ms
                cap = bin_len + (self.max_weight_ms if self.max_weight_ms is not None else bin_len)
                if record.weight_ms > cap:
                    raise fail(f"weight_ms {record.weight_ms} exceeds bin length + max_weight_ms")
            case _:
                latest = record.ts_ms
        if end is not None and latest > end:
            raise fail(f"time {latest} ms is after the processed coverage end {end} ms")


def read_visitor_bundle(
    events_path: Path,
    *,
    expected_run_id: str,
    project_root: Path,
    include_streams: bool = True,
) -> VisitorBundle:
    """Validate events (and, optionally, the analytical streams) of one output directory."""
    events = read_visitor_events_jsonl(events_path, expected_run_id=expected_run_id)
    directory = events_path.parent
    if not include_streams:
        camera = events[0].camera_id if events else directory.name
        return VisitorBundle(expected_run_id, camera, tuple(events), {}, {}, ())

    report = _read_report(directory)
    camera_id = report.get("camera_id")
    if not isinstance(camera_id, str) or report.get("run_id") != expected_run_id:
        raise ExternalEventFormatError(
            str(directory / "report.json"), 0, "report.json run_id/camera_id do not match"
        )
    provenance = build_provenance(report, project_root)
    coverage_end = _get(provenance, "processing", "last_ts_ms")
    max_weight = _get(provenance, "thresholds", "spatial", "max_weight_ms")
    bounds = _Bounds(
        coverage_end if isinstance(coverage_end, int) else None,
        max_weight if isinstance(max_weight, int) else None,
    )

    streams: dict[str, StreamData] = {}
    missing: list[str] = []
    for name, filename in STREAM_FILES.items():
        path = directory / filename
        if not path.is_file():
            missing.append(name)
            continue
        streams[name] = _read_stream(path, name, expected_run_id, camera_id, bounds)

    sessions = streams.get("sessions")
    if sessions is not None:
        known = {r.session_id for r, _ in sessions.records if isinstance(r, VisitorSession)}
        for name in ("zone_interactions", "spatial_observations"):
            data = streams.get(name)
            if data is None:
                continue
            for record, _ in data.records:
                session_id = getattr(record, "session_id", None)
                if session_id is not None and session_id not in known:
                    raise ExternalEventFormatError(
                        str(directory / STREAM_FILES[name]),
                        0,
                        f"session_id {session_id!r} is not in sessions.jsonl",
                    )
    return VisitorBundle(
        expected_run_id, camera_id, tuple(events), streams, provenance, tuple(missing)
    )


def read_media_report(
    path: Path, *, camera_id: str, expected_report_run_id: str | None
) -> RunMedia:
    """Media timing from a Stage 3 decoder report (`outputs/reports/<run>/<camera>.json`)."""

    def fail(detail: str) -> ExternalEventFormatError:
        return ExternalEventFormatError(str(path), 0, detail)

    try:
        report = _loads(path.read_text(encoding="utf-8-sig"))
    except ValueError as exc:
        raise fail(f"invalid JSON: {exc}") from exc
    if not isinstance(report, dict):
        raise fail("expected a JSON object")
    if report.get("status") != "completed":
        raise fail("decoder report is not completed")
    if report.get("camera_id") != camera_id:
        raise fail(f"decoder report camera {report.get('camera_id')!r} is not {camera_id!r}")
    if expected_report_run_id is not None and report.get("run_id") != expected_report_run_id:
        raise fail(
            f"decoder report run {report.get('run_id')!r} is not the tracking run "
            f"{expected_report_run_id!r} of this export"
        )
    if _get(report, "source", "source_type") != "file":
        raise fail("only recorded files have a media reference")
    timeline = report.get("timeline") or {}
    check = report.get("metadata_check") or {}
    first = _get(timeline, "first_decoded_ts_ms")
    if first != 0:
        raise fail("first decoded frame is not at 0 ms; the media offset cannot be established")
    full = (
        check.get("reached_end_of_stream") is True
        and check.get("frame_count_status") == "consistent"
        and report.get("end_reason") == "eof"
    )
    last = _get(timeline, "last_decoded_ts_ms")
    span = check.get("decoded_span_ms")
    if full and (not isinstance(last, int) or last != span):
        raise fail("decoded span and last decoded timestamp disagree")
    label = _get(report, "source", "source_label")
    fps = _get(report, "source", "nominal_fps")
    try:
        return RunMedia(
            camera_id=camera_id,
            media_id=Path(label).name if isinstance(label, str) else "unknown",
            duration_ms=last if full else None,
            duration_verified=full,
            offset_ms=0,
            coverage_start_ms=_get(timeline, "first_processed_ts_ms"),
            coverage_end_ms=_get(timeline, "last_processed_ts_ms"),
            frame_count=check.get("frames_decoded") if full else None,
            nominal_fps=fps if isinstance(fps, int | float) and fps > 0 else None,
            source={
                "kind": "decoder_report",
                "report_run_id": report.get("run_id"),
                "report_file": path.name,
                "timing_quality": _get(report, "timing", "quality"),
                "frame_count_status": check.get("frame_count_status"),
                "reached_end_of_stream": check.get("reached_end_of_stream"),
                "reported_duration_ms": check.get("reported_duration_ms"),
                "note": "duration_ms = last decoded frame timestamp (decoded span); "
                "container metadata is reported, not trusted",
            },
        )
    except ValidationError as exc:
        raise fail(f"invalid media timing: {exc.error_count()} error(s)") from exc
