"""Input reading, output files and the report of one visitor-event run.

Layout (one directory per run and camera, never shared):

    outputs/visitor_events/<run_id>/<camera_id>/
        events.jsonl              existing domain events (entered, exited, cashier_visited,
                                  track_lost) - valid `domain.events.Event` lines
        crossings.jsonl           every gate decision, confirmed and uncertain
        sessions.jsonl            one SessionRecord per visitor session
        zone_interactions.jsonl   qualifying zone stays (queue stays with outcome)
        spatial_observations.jsonl  reliable floor positions per track and time bin
        queue_samples.jsonl       queue length on the sampling grid
        report.json               provenance, configuration, statistics, metrics, warnings
        annotated.mp4             optional verification video

Outputs are written to `<camera_id>.partial/` and renamed when the run
completed; an existing run directory is never replaced without `overwrite`.
"""

import hashlib
import json
import os
import shutil
from collections.abc import Iterable, Iterator
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import TracebackType
from typing import IO, Final, Self

from pydantic import BaseModel, ValidationError

from delever_visitors.domain.events import dump_event_json
from delever_visitors.domain.tracks import TrackedFrameRecord
from delever_visitors.vision.export.observations import safe_path_component
from delever_visitors.vision.visitor_events.config import CameraConfig
from delever_visitors.vision.visitor_events.engine import (
    EngineBatch,
    VisitorEventEngine,
    summarize_durations,
)
from delever_visitors.vision.visitor_events.errors import (
    VisitorEventsInputError,
    VisitorEventsOutputExistsError,
)
from delever_visitors.vision.visitor_events.stitching import stitch

REPORT_SCHEMA_VERSION: Final = "1.0"
OUTPUT_FILES: Final = (
    "events.jsonl",
    "crossings.jsonl",
    "sessions.jsonl",
    "zone_interactions.jsonl",
    "spatial_observations.jsonl",
    "queue_samples.jsonl",
)
INTERPRETATION: Final = (
    "A counter interaction is observed presence at the customer side of the counter, not a "
    "purchase. A completed visit without an observed counter interaction is not proof that no "
    "purchase happened. Track and session IDs are tracker identities, not people. Uncertain "
    "crossing candidates are excluded from all totals. Thresholds are uncalibrated starting "
    "values; no accuracy is claimed without labelled observations."
)


# --- Input -----------------------------------------------------------------------------


def tracking_report_for(tracks_path: Path) -> Path | None:
    """`outputs/reports/<run>/<cam>.tracking.json` next to `outputs/tracks/<run>/<cam>.jsonl`."""
    if tracks_path.parent.parent.name != "tracks" or not tracks_path.name.endswith(".jsonl"):
        return None
    camera = tracks_path.name.removesuffix(".jsonl")
    run = tracks_path.parent.name
    candidate = tracks_path.parent.parent.parent / "reports" / run / f"{camera}.tracking.json"
    return candidate if candidate.is_file() else None


def check_input_file(tracks_path: Path, *, allow_unverified: bool) -> dict[str, object]:
    """Refuse partial or failed tracking outputs; return provenance information."""
    if not tracks_path.is_file():
        raise VisitorEventsInputError(f"Tracking file not found: {tracks_path}")
    if tracks_path.name.endswith(".partial") or ".partial" in tracks_path.suffixes:
        raise VisitorEventsInputError(
            f"{tracks_path} is a partial tracking output (still being written or interrupted)"
        )
    if tracks_path.name.endswith(".summaries.jsonl"):
        raise VisitorEventsInputError(f"{tracks_path} is a track summary file, not frame records")
    report_path = tracking_report_for(tracks_path)
    status: str | None = None
    report_parameters: object = None
    if report_path is not None:
        try:
            report = json.loads(report_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise VisitorEventsInputError(f"Unreadable tracking report {report_path}") from exc
        status = str(report.get("status")) if isinstance(report, dict) else None
        if isinstance(report, dict):
            report_parameters = report.get("parameters")
    if status != "completed" and not allow_unverified:
        reason = "no tracking report found" if report_path is None else f"status {status!r}"
        raise VisitorEventsInputError(
            f"Tracking input {tracks_path} is not verified as completed ({reason}); "
            "pass --allow-unverified-input to process it anyway"
        )
    return {
        "tracks_path": str(tracks_path),
        "tracks_sha256": file_sha256(tracks_path),
        "tracking_report": None if report_path is None else str(report_path),
        "tracking_report_status": status,
        "tracking_parameters": report_parameters,
    }


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_tracking_records(path: Path) -> Iterator[TrackedFrameRecord]:
    """Stream validated frame records; errors name the line, never echo its content."""
    with path.open("r", encoding="utf-8-sig") as handle:
        for line_number, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            try:
                yield TrackedFrameRecord.model_validate_json(line)
            except ValidationError as exc:
                first = exc.errors(include_url=False)[0]
                where = ".".join(str(p) for p in first["loc"]) or "<record>"
                raise VisitorEventsInputError(
                    f"{path}:{line_number}: not a valid tracking frame record "
                    f"({where}: {first['msg']})"
                ) from exc


# --- Output ----------------------------------------------------------------------------


class VisitorEventPaths:
    def __init__(self, output_root: Path, run_id: str, camera_id: str) -> None:
        run = safe_path_component("run_id", run_id)
        camera = safe_path_component("camera_id", camera_id)
        self.directory = output_root / "visitor_events" / run / camera
        self.partial = output_root / "visitor_events" / run / f"{camera}.partial"

    def file(self, name: str) -> Path:
        return self.directory / name

    @property
    def report(self) -> Path:
        return self.directory / "report.json"

    @property
    def annotated_video(self) -> Path:
        return self.directory / "annotated.mp4"

    def prepare(self, *, overwrite: bool) -> None:
        existing = [p for p in (self.directory, self.partial) if p.exists()]
        if existing and not overwrite:
            names = ", ".join(str(p) for p in existing)
            raise VisitorEventsOutputExistsError(
                f"Visitor-event output already exists ({names}); use a new run ID or --overwrite"
            )
        for path in existing:
            shutil.rmtree(path)
        self.partial.mkdir(parents=True)


class OutputWriters:
    """Line-buffered JSONL writers into the partial directory."""

    def __init__(self, paths: VisitorEventPaths) -> None:
        self._paths = paths
        self._handles: dict[str, IO[str]] = {}
        self.counts: dict[str, int] = dict.fromkeys(OUTPUT_FILES, 0)

    def __enter__(self) -> Self:
        for name in OUTPUT_FILES:
            self._handles[name] = (self._paths.partial / name).open("w", encoding="utf-8")
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        for handle in self._handles.values():
            handle.close()

    def _write(self, name: str, line: str) -> None:
        self._handles[name].write(line + "\n")
        self.counts[name] += 1

    def write(self, batch: EngineBatch) -> None:
        for event in batch.events:
            self._write("events.jsonl", dump_event_json(event))
        groups: tuple[tuple[str, list[BaseModel]], ...] = (
            ("crossings.jsonl", list(batch.crossings)),
            ("sessions.jsonl", list(batch.sessions)),
            ("zone_interactions.jsonl", list(batch.interactions)),
            ("spatial_observations.jsonl", list(batch.spatial)),
            ("queue_samples.jsonl", list(batch.queue_samples)),
        )
        for name, records in groups:
            for record in records:
                self._write(name, record.model_dump_json())


@dataclass(frozen=True, slots=True)
class ProcessResult:
    directory: Path
    report: dict[str, object]


def _rate(numerator: int, denominator: int) -> dict[str, object]:
    return {
        "numerator": numerator,
        "denominator": denominator,
        "value": None if denominator == 0 else round(numerator / denominator, 4),
    }


def build_report(
    engine: VisitorEventEngine,
    *,
    status: str,
    error: str | None,
    provenance: dict[str, object],
    config_path: Path | None,
    started_at: datetime,
    counts: dict[str, int],
) -> dict[str, object]:
    m, stats, config = engine.metrics, engine.stats, engine.config
    queue_waiting = m.queue_outcomes
    report: dict[str, object] = {
        "schema_version": REPORT_SCHEMA_VERSION,
        "run_id": engine.run_id,
        "camera_id": engine.camera_id,
        "status": status,
        "error": error,
        "started_at_utc": started_at.isoformat(),
        "finished_at_utc": datetime.now(UTC).isoformat(),
        "input": {
            **provenance,
            "tracking_run_id": engine.input_run_id,
            "config_path": None if config_path is None else str(config_path),
            "config_status": config.status,
            "geometry_source": config.geometry_source,
        },
        "effective_config": json.loads(config.model_dump_json()),
        "outputs": {name: counts.get(name, 0) for name in OUTPUT_FILES},
        "counts": {
            "confirmed_entries": m.entries_counted,
            "confirmed_exits": m.exits_counted,
            "counting_gates": [g.gate_id for g in config.counting_gates],
            "scope": (
                "monitored-door entries/exits at the counting gates listed above, not total "
                "visitors of the venue"
            ),
            "crossings_by_gate": dict(sorted(m.crossings_by_gate.items())),
            "confirmed_crossings_at_non_counting_gates": {
                "entries": m.entries_confirmed_uncounted_gate,
                "exits": m.exits_confirmed_uncounted_gate,
            },
            "uncertain_entry_candidates": {
                "total": sum(m.uncertain_entries.values()),
                "by_reason": dict(sorted(m.uncertain_entries.items())),
            },
            "uncertain_exit_candidates": {
                "total": sum(m.uncertain_exits.values()),
                "by_reason": dict(sorted(m.uncertain_exits.items())),
            },
            "sessions": {
                "total": sum(m.sessions_by_origin.values()),
                "by_origin": dict(sorted(m.sessions_by_origin.items())),
                "by_end": dict(sorted(m.sessions_by_end.items())),
            },
            "completed_visits": m.completed_visits,
            "completed_visits_with_counter_interaction": m.completed_with_counter,
            "completed_visits_without_counter_interaction": m.completed_without_counter,
            "incomplete_sessions": m.incomplete_sessions,
            "completed_visits_assessable": m.completed_assessable,
            "completed_visits_not_assessable": m.completed_visits - m.completed_assessable,
            "observed_counter_interaction_rate": {
                **_rate(m.completed_assessable_with_counter, m.completed_assessable),
                "definition": (
                    "completed (confirmed entry and exit at counting gates), sufficiently "
                    "observed visits with a qualifying counter interaction / all such visits"
                ),
            },
            "potentially_unserved_departures": {
                "count": len(m.potentially_unserved),
                "session_ids": m.potentially_unserved,
                "definition": (
                    "completed, sufficiently observed visits without an observed counter "
                    "interaction and without an unresolved observation gap; not a verified "
                    "lost sale"
                ),
            },
            "counter_interactions": m.counter_interactions,
            "sessions_with_counter_interaction": m.sessions_with_counter,
            "zone_interactions_by_kind": dict(sorted(m.zone_interactions.items())),
        },
        "queue": {
            "zones": {
                zone_id: {
                    "peak_waiting": m.queue_peak_waiting.get(zone_id, 0),
                    "peak_ts_ms": m.queue_peak_ts_ms.get(zone_id),
                    "waiting_at_end": m.queue_current_waiting.get(zone_id, 0),
                    "mean_waiting_time_weighted": (
                        None
                        if not m.queue_observed_ms.get(zone_id)
                        else round(
                            m.queue_waiting_integral.get(zone_id, 0) / m.queue_observed_ms[zone_id],
                            3,
                        )
                    ),
                }
                for zone_id in sorted(m.queue_peak_waiting)
            },
            "outcomes": dict(sorted(queue_waiting.items())),
            "waiting_reached_service": queue_waiting.get("waiting:reached_service", 0),
            "waiting_left_before_service": queue_waiting.get("waiting:left_queue_area", 0),
            "waiting_unknown_outcome": queue_waiting.get("waiting:unknown", 0),
            "candidates_not_confirmed_waiting": sum(
                v for k, v in queue_waiting.items() if k.startswith("candidate:")
            ),
            "observed_wait_durations": summarize_durations(m.queue_waits_ms),
        },
        "durations": {
            "completed_visit": summarize_durations(m.visit_durations_ms),
            "zone_dwell": {
                zone_id: summarize_durations(values)
                for zone_id, values in sorted(m.zone_dwell_ms.items())
            },
        },
        "diagnostics": {
            "processing": asdict(stats),
            "gates": asdict(engine.gate_diagnostics),
        },
        "interpretation": INTERPRETATION,
        "warnings": _warnings(engine),
    }
    return report


def _warnings(engine: VisitorEventEngine) -> list[str]:
    config, stats = engine.config, engine.stats
    warnings: list[str] = []
    if config.status == "draft":
        warnings.append("camera geometry is a draft: crossings and zones are not yet verified")
    if not config.counting_gates:
        warnings.append("no counting gate: confirmed entries/exits and completed visits stay 0")
    if not config.zones_of("counter"):
        warnings.append("no counter zone: counter interactions cannot be observed")
    if stats.records == 0:
        warnings.append("the tracking input contained no records")
    if stats.frame_size_mismatches:
        warnings.append(
            f"{stats.frame_size_mismatches} records have a frame size other than the configured"
        )
    if stats.record_gaps_over_max_gap:
        warnings.append(
            f"{stats.record_gaps_over_max_gap} gaps between records exceed zones.max_gap_ms "
            f"(largest {stats.max_record_gap_ms} ms): dwell is not bridged across them"
        )
    if stats.predicted_ignored:
        warnings.append(f"{stats.predicted_ignored} predicted positions were ignored")
    unreliable = stats.unreliable_clipped + stats.unreliable_occluded + stats.unreliable_unstable
    if stats.confirmed_observations and unreliable / stats.confirmed_observations > 0.25:
        warnings.append(
            f"{unreliable} of {stats.confirmed_observations} confirmed observations had no "
            "reliable floor position (clipped, occluded or unstable box)"
        )
    warnings.append("thresholds are uncalibrated starting values; no accuracy is claimed")
    return warnings


def process_tracking_file(
    *,
    tracks_path: Path,
    config: CameraConfig,
    config_path: Path | None,
    run_id: str,
    output_root: Path,
    overwrite: bool = False,
    allow_unverified_input: bool = False,
) -> ProcessResult:
    """Run the engine over one tracking JSONL file and publish all outputs."""
    started = datetime.now(UTC)
    provenance = check_input_file(tracks_path, allow_unverified=allow_unverified_input)
    paths = VisitorEventPaths(output_root, run_id, config.camera_id)
    paths.prepare(overwrite=overwrite)
    engine = VisitorEventEngine(config, run_id=run_id)
    writers = OutputWriters(paths)
    status, error = "completed", None
    stitching: dict[str, object] | None = None
    try:
        with writers:
            records: Iterable[TrackedFrameRecord] = read_tracking_records(tracks_path)
            if config.stitching is not None:
                # Experimental: the whole (finite) recording is read to link tracklets.
                result = stitch(list(records), config, config.stitching, run_id=run_id)
                records = result.records
                (paths.partial / "associations.jsonl").write_text(
                    "".join(a.model_dump_json() + "\n" for a in result.associations),
                    encoding="utf-8",
                )
                stitching = {
                    "parameters": json.loads(config.stitching.model_dump_json()),
                    "summary": result.summary(),
                    "journeys": result.journeys,
                }
            for record in records:
                writers.write(engine.process(record))
            writers.write(engine.finish())
    except (VisitorEventsInputError, OSError) as exc:
        status, error = "failed", str(exc)
        report = build_report(
            engine,
            status=status,
            error=error,
            provenance=provenance,
            config_path=config_path,
            started_at=started,
            counts=writers.counts,
        )
        _write_json(paths.partial / "report.json", report)
        raise
    report = build_report(
        engine,
        status=status,
        error=error,
        provenance=provenance,
        config_path=config_path,
        started_at=started,
        counts=writers.counts,
    )
    if stitching is not None:
        report["stitching"] = stitching
    _write_json(paths.partial / "report.json", report)
    os.replace(paths.partial, paths.directory)
    return ProcessResult(paths.directory, report)


def _write_json(path: Path, data: dict[str, object]) -> None:
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def update_report(path: Path, updates: dict[str, object]) -> None:
    report = json.loads(path.read_text(encoding="utf-8"))
    report.update(updates)
    _write_json(path, report)
