"""Internal importer for the table pipeline's JSONL handoff (Otabek's format).

Not exposed through the HTTP API: public endpoints never accept server file
paths. Used by `python -m delever_visitors.cli.import_table_events` and tests.

The file is parsed by the Stage 1 adapter (which preserves every producer
value) and stored through `EventIngestionService` as one atomic batch, so a
repeated import of the same file inserts nothing new.
"""

import asyncio
import math
from collections.abc import Mapping, Sequence
from contextlib import suppress
from pathlib import Path
from typing import Any, Final

from pydantic import JsonValue
from sqlalchemy.ext.asyncio import AsyncSession

from delever_visitors.application.event_ingestion import EventIngestionService
from delever_visitors.application.runs import RunService
from delever_visitors.core.errors import (
    DeleverVisitorsError,
    ExternalEventFormatError,
    RunAlreadyExistsError,
)
from delever_visitors.domain.analytics.inventory import (
    INVENTORY_METADATA_KEY,
    CameraInventory,
    parse_run_inventory,
)
from delever_visitors.domain.event_batches import IngestionResult
from delever_visitors.domain.events import VISITOR_EVENT_TYPES, TableEvent
from delever_visitors.domain.media import RunMedia
from delever_visitors.domain.queries import EventQuery
from delever_visitors.domain.runs import NewRun, RunMode
from delever_visitors.infrastructure.database.repositories import EventRepository, RunRepository
from delever_visitors.infrastructure.database.visitor_stream_repositories import (
    VisitorStreamRepository,
)
from delever_visitors.integrations.table_pipeline_jsonl import read_table_events_jsonl
from delever_visitors.integrations.table_run_manifest import TableRunManifest

TABLE_RECORDINGS_METADATA_KEY: Final = "table_recordings"

LEGACY_CAMERA_ALIASES: Final[Mapping[str, str]] = {
    # unoccupied_tables before contract 1.1 named the MEVA café camera "cam_g421".
    "cam_g421": "G421",
}
"""Producer camera ids known to name another camera of this project."""


# --- Camera identity (Stage 8B) --------------------------------------------------------


class LegacyCameraIdError(DeleverVisitorsError):
    """Events use a known legacy producer camera id and no alias was requested."""

    def __init__(self, camera_id: str, canonical: str) -> None:
        self.camera_id = camera_id
        self.canonical = canonical
        super().__init__(
            f"camera_id {camera_id!r} is the legacy producer name of camera {canonical!r}; "
            f"re-run the producer (contract 1.1 writes {canonical!r}) or import with "
            f"--camera-alias {camera_id}={canonical}"
        )


def parse_camera_alias(text: str) -> tuple[str, str]:
    """`"cam_g421=G421"` -> `("cam_g421", "G421")`."""
    producer, sep, canonical = text.partition("=")
    if not sep or not producer or not canonical or any(c.isspace() for c in text):
        raise ValueError(f"camera alias must look like PRODUCER_ID=CAMERA_ID, got {text!r}")
    if producer == canonical:
        raise ValueError("a camera alias must map to a different camera id")
    return producer, canonical


def apply_camera_aliases(
    events: Sequence[TableEvent], aliases: Mapping[str, str]
) -> list[TableEvent]:
    """Map producer camera ids to canonical ones, keeping the original in
    `producer_camera_id`. Event ids, incident ids and timestamps are never changed.

    Without an alias, a known legacy camera id is refused (`LegacyCameraIdError`), so
    `cam_g421` and `G421` can never become two cameras of one café by accident.
    """
    mapped: list[TableEvent] = []
    for event in events:
        canonical = aliases.get(event.camera_id)
        if canonical is None:
            legacy = LEGACY_CAMERA_ALIASES.get(event.camera_id)
            if legacy is not None:
                raise LegacyCameraIdError(event.camera_id, legacy)
            mapped.append(event)
            continue
        mapped.append(
            event.model_copy(update={"camera_id": canonical, "producer_camera_id": event.camera_id})
        )
    return mapped


def alias_inventory(inventory: CameraInventory, aliases: Mapping[str, str]) -> CameraInventory:
    canonical = aliases.get(inventory.camera_id)
    return inventory if canonical is None else inventory.model_copy(update={"camera_id": canonical})


# --- Recording identity (Stage 8B) -----------------------------------------------------


class RecordingMismatchError(DeleverVisitorsError):
    """The table events describe another recording than the run already holds."""

    def __init__(self, run_id: str, camera_id: str, what: str) -> None:
        self.run_id = run_id
        self.camera_id = camera_id
        super().__init__(f"Run {run_id!r} camera {camera_id!r}: {what}")


def check_manifest_matches_events(
    manifest: TableRunManifest, run_id: str, events: Sequence[TableEvent], source_name: str
) -> None:
    """The manifest must describe this run and the (canonical) camera of every event."""

    def fail(detail: str) -> ExternalEventFormatError:
        return ExternalEventFormatError(source_name, 0, detail)

    if manifest.run_id != run_id:
        raise fail(f"manifest run_id {manifest.run_id!r} differs from --run-id {run_id!r}")
    cameras = {event.camera_id for event in events}
    if cameras and cameras != {manifest.camera_id}:
        raise fail(
            f"manifest camera_id {manifest.camera_id!r} does not match the events' cameras "
            f"{sorted(cameras)}"
        )
    end = manifest.recording.duration_ms
    late = [event.event_id for event in events if end is not None and event.ts_ms > end]
    if late:
        raise fail(f"{len(late)} event(s) are later than the recording's duration_ms {end}")


def check_recording_identity(
    run_id: str,
    camera_id: str,
    manifest: TableRunManifest | None,
    stored_media: RunMedia | None,
    stored_recording: Mapping[str, JsonValue] | None,
) -> None:
    """Refuse table events whose recording differs from what the run already holds.

    * The run has media for this camera (e.g. a visitor export): a manifest is
      required, and its file name, frame count and frame rate must match.
    * The run recorded a table recording identity earlier: the SHA-256 must match.
    """
    if stored_media is None and stored_recording is None:
        return
    if manifest is None:
        raise RecordingMismatchError(
            run_id,
            camera_id,
            "the run already holds a recording for this camera; table events need the "
            "producer's run manifest (--manifest) to prove they come from the same file",
        )
    recording = manifest.recording
    if stored_media is not None:
        if stored_media.offset_ms != manifest.timeline.offset_ms:
            raise RecordingMismatchError(run_id, camera_id, "media offset_ms differs")
        if stored_media.media_id != recording.media_id:
            raise RecordingMismatchError(
                run_id,
                camera_id,
                f"recording {recording.media_id!r} is not the run's media "
                f"{stored_media.media_id!r}",
            )
        if (
            stored_media.frame_count is not None
            and recording.frame_count is not None
            and stored_media.frame_count != recording.frame_count
        ):
            raise RecordingMismatchError(run_id, camera_id, "frame_count differs")
        if (
            stored_media.nominal_fps is not None
            and recording.fps is not None
            and not math.isclose(stored_media.nominal_fps, recording.fps, rel_tol=1e-3)
        ):
            raise RecordingMismatchError(run_id, camera_id, "frame rate differs")
        stored_sha = stored_media.source.get("sha256")
        if isinstance(stored_sha, str) and stored_sha != recording.sha256:
            raise RecordingMismatchError(run_id, camera_id, "recording SHA-256 differs")
    if stored_recording is not None and stored_recording.get("sha256") != recording.sha256:
        raise RecordingMismatchError(
            run_id, camera_id, "recording SHA-256 differs from the run's table recording"
        )


def table_recordings_metadata(manifest: TableRunManifest | None) -> dict[str, JsonValue]:
    if manifest is None:
        return {}
    return {TABLE_RECORDINGS_METADATA_KEY: {manifest.camera_id: manifest.recording_identity()}}


def stored_table_recording(
    metadata: Mapping[str, object], camera_id: str
) -> Mapping[str, JsonValue] | None:
    recordings = metadata.get(TABLE_RECORDINGS_METADATA_KEY)
    if not isinstance(recordings, Mapping):
        return None
    entry = recordings.get(camera_id)
    return entry if isinstance(entry, Mapping) else None


async def import_table_events_jsonl(
    session: AsyncSession, run_id: str, path: Path
) -> IngestionResult:
    """Parse `path` and ingest every record into the existing run `run_id`.

    Raises `ExternalEventFormatError` (nothing stored) for a malformed line,
    `EventRunMismatchError` if a record names another run, and the usual
    ingestion errors otherwise.
    """
    # File reading is blocking I/O; keep it off the event loop.
    events = await asyncio.to_thread(read_table_events_jsonl, path)
    return await EventIngestionService(session).ingest(run_id, apply_camera_aliases(events, {}))


class LegacyTimelineError(DeleverVisitorsError):
    """A pre-1.1 timestamp does not sit on the documented OpenCV grid, so it is not corrected."""

    def __init__(self, event_id: str, ts_ms: int) -> None:
        self.event_id = event_id
        self.ts_ms = ts_ms
        super().__init__(
            f"event {event_id!r}: ts_ms {ts_ms} is not a pre-1.1 OpenCV frame time "
            "(round((frame + 2) * 1000 / fps)); refusing to correct it"
        )


LEGACY_OPENCV_LEAD_FRAMES: Final = 2
"""Pre-1.1 producer: CAP_PROP_POS_MSEC read after read() is two frames ahead (verified
frame by frame on both MEVA G421 recordings, docs/stage_8b_verification.md)."""


def correct_legacy_opencv_timeline(events: Sequence[TableEvent], fps: float) -> list[TableEvent]:
    """Move pre-1.1 producer timestamps onto the frame-index timeline.

    Each legacy `ts_ms` must equal `round((k + 2) * 1000 / fps)` for an integer frame
    `k >= 0`; it becomes `round(k * 1000 / fps)` and the original is kept in
    `producer_ts_ms`. Event ids, incident ids and durations (differences) are unchanged.
    Files with contract 1.1 fields are refused: they already use the frame-index timeline.
    """
    if not math.isfinite(fps) or fps <= 0:
        raise ValueError("fps must be a positive number")
    corrected: list[TableEvent] = []
    for event in events:
        if event.producer_ts_ms is not None or any(
            getattr(event, name, None) is not None
            for name in ("departure_ms", "dirty_since_ms", "clear_since_ms")
        ):
            raise LegacyTimelineError(event.event_id, event.ts_ms)
        frame = round(event.ts_ms * fps / 1000) - LEGACY_OPENCV_LEAD_FRAMES
        if frame < 0 or round((frame + LEGACY_OPENCV_LEAD_FRAMES) * 1000 / fps) != event.ts_ms:
            raise LegacyTimelineError(event.event_id, event.ts_ms)
        corrected.append(
            event.model_copy(
                update={"ts_ms": round(frame * 1000 / fps), "producer_ts_ms": event.ts_ms}
            )
        )
    return corrected


async def _has_visitor_data(session: AsyncSession, run_id: str, camera_id: str) -> bool:
    found = await EventRepository(session).query(
        run_id,
        EventQuery(camera_id=camera_id, event_types=VISITOR_EVENT_TYPES, limit=1),
    )
    return bool(found)


async def import_table_run(
    session: AsyncSession,
    run_id: str,
    events: Sequence[TableEvent],
    *,
    source_name: str,
    inventories: Sequence[CameraInventory] = (),
    manifest: TableRunManifest | None = None,
    aliases: Mapping[str, str] | None = None,
    create_run: bool = False,
    legacy_timeline_fps: float | None = None,
) -> IngestionResult:
    """Validate camera, recording and inventory identity, then ingest (Stage 8B).

    Everything is checked before any event is stored:

    * legacy camera ids (unless an explicit alias maps them) and, on request, the
      verified pre-1.1 timeline correction;
    * the manifest against the events;
    * the recording against the run's stored media and table recording. Table events
      may join a run that already holds visitor data for the camera only when that run
      has verified media AND the manifest proves the same recording;
    * the inventory against the run. A run that has no inventory for the camera yet
      (e.g. a visitor run) receives it append-only, but only with a verified recording.
    """
    alias_map = dict(aliases or {})
    mapped = apply_camera_aliases(events, alias_map)
    if legacy_timeline_fps is not None:
        mapped = correct_legacy_opencv_timeline(mapped, legacy_timeline_fps)
    configs = [alias_inventory(inventory, alias_map) for inventory in inventories]
    if configs:
        check_inventory_cameras(mapped, configs, source_name)
    if manifest is not None:
        check_manifest_matches_events(manifest, run_id, mapped, source_name)

    runs = RunService(session)
    if create_run:
        metadata: dict[str, JsonValue] = {}
        if configs:
            metadata.update(inventory_metadata(configs))
        metadata.update(table_recordings_metadata(manifest))
        with suppress(RunAlreadyExistsError):
            await runs.create_run(NewRun(run_id=run_id, mode=RunMode.RECORDED, metadata=metadata))
    run = await runs.get_run(run_id)
    stored_inventories, _ = parse_run_inventory(run.metadata)

    attach: dict[str, dict[str, Any]] = {}
    async with session.begin():
        repo = VisitorStreamRepository(session)
        for camera_id in sorted({event.camera_id for event in mapped}):
            stored_media = await repo.get_media(run_id, camera_id)
            camera_manifest = (
                manifest if manifest is not None and manifest.camera_id == camera_id else None
            )
            if stored_media is None and await _has_visitor_data(session, run_id, camera_id):
                raise RecordingMismatchError(
                    run_id,
                    camera_id,
                    "the run holds visitor data for this camera without verified media, so "
                    "the table events cannot be proven to come from the same recording",
                )
            check_recording_identity(
                run_id,
                camera_id,
                camera_manifest,
                stored_media,
                stored_table_recording(run.metadata, camera_id),
            )
            config = next((c for c in configs if c.camera_id == camera_id), None)
            if config is None or camera_id in stored_inventories:
                continue
            # The run exists without an inventory for this camera: attach it append-only,
            # only when the recording is verified (manifest checked against stored media
            # or a stored table recording above).
            verified = camera_manifest is not None and (
                stored_media is not None
                or stored_table_recording(run.metadata, camera_id) is not None
            )
            if not verified or camera_manifest is None:
                raise RunInventoryMismatchError(run_id, camera_id)
            attach.setdefault(INVENTORY_METADATA_KEY, {})[camera_id] = config.model_dump(
                mode="json", exclude={"camera_id"}, exclude_none=True
            )
            attach.setdefault(TABLE_RECORDINGS_METADATA_KEY, {})[camera_id] = (
                camera_manifest.recording_identity()
            )
        if attach:
            await RunRepository(session).add_camera_metadata(run_id, attach)
    remaining = [c for c in configs if c.camera_id in stored_inventories]
    if remaining:
        await ensure_run_inventory(session, run_id, remaining)
    return await EventIngestionService(session).ingest(run_id, mapped)


# --- Camera inventory (Stage 5B.1) ----------------------------------------------------


class RunInventoryMismatchError(DeleverVisitorsError):
    """The run already exists with a different (or no) inventory for a camera."""

    def __init__(self, run_id: str, camera_id: str) -> None:
        self.run_id = run_id
        self.camera_id = camera_id
        super().__init__(
            f"Analysis run {run_id!r} already exists without this inventory for camera "
            f"{camera_id!r}; run metadata cannot change, use a new run_id"
        )


def inventory_metadata(inventories: Sequence[CameraInventory]) -> dict[str, JsonValue]:
    """Run metadata holding the validated inventories (`camera_inventory` key)."""
    cameras = [inventory.camera_id for inventory in inventories]
    if len(cameras) != len(set(cameras)):
        raise ValueError("each camera may have only one configuration")
    entries: dict[str, JsonValue] = {
        inventory.camera_id: inventory.model_dump(
            mode="json", exclude={"camera_id"}, exclude_none=True
        )
        for inventory in inventories
    }
    return {INVENTORY_METADATA_KEY: entries}


def check_inventory_cameras(
    events: Sequence[TableEvent], inventories: Sequence[CameraInventory], source_name: str
) -> None:
    """Every configuration must describe a camera that appears in the event file."""
    cameras = {event.camera_id for event in events}
    for inventory in inventories:
        if inventory.camera_id not in cameras:
            raise ExternalEventFormatError(
                inventory.source or "<camera config>",
                0,
                f"camera_id {inventory.camera_id!r} does not match any camera in {source_name}",
            )


async def ensure_run_inventory(
    session: AsyncSession, run_id: str, inventories: Sequence[CameraInventory]
) -> None:
    """Check that the stored run carries exactly these inventories."""
    run = await RunService(session).get_run(run_id)
    stored, _ = parse_run_inventory(run.metadata)
    for inventory in inventories:
        existing = stored.get(inventory.camera_id)
        # An inventory stored before Stage 8B has no geometry; it still matches on the
        # fields it does store (see CameraInventory.compatible_with).
        if existing is None or not existing.compatible_with(inventory):
            raise RunInventoryMismatchError(run_id, inventory.camera_id)
