"""Stage 8B cleaning workflow and integration identity against a real PostgreSQL database.

All table events here are hand-written synthetic producer lines (runs "syn_s8b_*",
contract 1.1 format); they are not camera inference. Covered:

* camera identity: a legacy `cam_g421` file is refused without an alias, imported with
  `cam_g421=G421` (event ids unchanged, original kept), and a reimport is a no-op;
* recording identity: a run holding G421 media refuses table events without a
  manifest or with another recording's manifest, and accepts the same recording;
* inventory: geometry and monitoring settings survive the database and the API, and an
  inventory stored before Stage 8B (no geometry) still matches its config;
* monitoring switched off during an assignment is never a cleaning (HTTP, two clients);
* reoccupation before clearing ends the assignment and refuses later actions;
* concurrent claims by two employees store exactly one.
"""

import asyncio
import json
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import func, select

from delever_visitors.api.app import create_app
from delever_visitors.application.replay import ReplayService
from delever_visitors.application.runs import RunService
from delever_visitors.application.table_import import (
    LegacyCameraIdError,
    RecordingMismatchError,
    import_table_run,
)
from delever_visitors.core.async_runner import run_async
from delever_visitors.core.settings import Settings
from delever_visitors.domain.actions import ActionRequest, InvalidIncidentActionError
from delever_visitors.domain.analytics.inventory import (
    INVENTORY_METADATA_KEY,
    CameraInventory,
    InventoryTable,
)
from delever_visitors.domain.events import TableEvent
from delever_visitors.domain.media import RunMedia
from delever_visitors.domain.runs import NewRun, RunMode
from delever_visitors.infrastructure.database.engine import Database
from delever_visitors.infrastructure.database.models import INCIDENT_ACTIONS, OPERATIONAL_EVENTS
from delever_visitors.infrastructure.database.visitor_stream_repositories import (
    VisitorStreamRepository,
)
from delever_visitors.integrations.table_camera_config import read_camera_config
from delever_visitors.integrations.table_pipeline_jsonl import read_table_events_jsonl
from delever_visitors.integrations.table_run_manifest import parse_table_run_manifest

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]
G421_CONFIG = ROOT.parent / "unoccupied_tables" / "configs" / "clips" / "g421_1720_cafe_lobby.json"
MAIN = "2018-03-07.17-20-00.17-25-00.school.G421.r13.avi"
CAL = "2018-03-07.16-50-00.16-55-00.school.G421.r13.avi"
SHA_MAIN = "722ab1b4873deda11731e6b4680a2daa2f5fb58a33cf5efe69f72bffc4e01576"
SHA_CAL = "88b21714a672c9a9355ef79b311024b5e2dc5ba0ce9635c6d1dc25b53a726786"
INC = "inc_T03_100000_syn"


def producer_lines(run_id: str, camera: str, ending: str) -> list[dict[str, Any]]:
    """A synthetic T03 episode in the contract 1.1 producer format."""
    common = {"run_id": run_id, "camera_id": camera, "table_id": "T03"}
    lines: list[dict[str, Any]] = [
        {**common, "event_id": "t_T03_0", "ts_ms": 0, "type": "table_state", "state": "occupied",
         "prev_state": "unknown", "reason": "initial_observation"},
        {**common, "event_id": "t_T03_65000", "ts_ms": 65_000, "type": "table_state",
         "state": "dirty", "prev_state": "occupied", "reason": "departure_with_items",
         "departure_ms": 40_000},
        {**common, "event_id": "c_T03_100000", "ts_ms": 100_000, "type": "cleaning_opened",
         "incident_id": INC, "duration_ms": 60_000, "dirty_since_ms": 40_000,
         "reason": "dirty_threshold_exceeded"},
    ]  # fmt: skip
    if ending == "dismissed":
        lines += [
            {**common, "event_id": "c_T03_130000", "ts_ms": 130_000, "type": "cleaning_dismissed",
             "incident_id": INC, "duration_ms": 90_000, "dirty_since_ms": 40_000,
             "reason": "dirty_monitoring_disabled"},
            {**common, "event_id": "t_T03_130000", "ts_ms": 130_000, "type": "table_state",
             "state": "clear", "prev_state": "dirty", "reason": "dirty_monitoring_disabled"},
        ]  # fmt: skip
    elif ending == "reoccupied":
        lines += [
            {**common, "event_id": "t_T03_120000", "ts_ms": 120_000, "type": "table_state",
             "state": "occupied", "prev_state": "dirty", "reason": "reoccupied_before_clearing"},
            {**common, "event_id": "c_T03_120000", "ts_ms": 120_000, "type": "review_needed",
             "incident_id": INC, "duration_ms": 80_000, "dirty_since_ms": 40_000,
             "reason": "reoccupied_before_clearing"},
        ]  # fmt: skip
    return lines


def write(path: Path, lines: list[dict[str, Any]]) -> Path:
    path.write_text("".join(json.dumps(x, separators=(",", ":")) + "\n" for x in lines))
    return path


def manifest(run_id: str, media_id: str = MAIN, sha: str = SHA_MAIN, frames: int = 9001) -> Any:
    return parse_table_run_manifest(
        json.dumps(
            {
                "manifest_version": "1.1",
                "run_id": run_id,
                "camera_id": "G421",
                "recording": {"media_id": media_id, "sha256": sha, "frame_count": frames,
                              "fps": 30.0, "duration_ms": 300_000},
                "timeline": {"ts_convention": "frame_index", "offset_ms": 0},
            }
        ),
        source_name="manifest.json",
    )  # fmt: skip


async def do_import(url: str, run_id: str, events: Sequence[TableEvent], **kwargs: Any) -> Any:
    async with Database.create(url) as database, database.session() as session:
        try:
            return await import_table_run(session, run_id, events, source_name="e.jsonl", **kwargs)
        except (LegacyCameraIdError, RecordingMismatchError) as exc:
            return type(exc).__name__


async def count_events(url: str, run_id: str) -> int:
    async with Database.create(url) as database, database.session() as session, session.begin():
        statement = (
            select(func.count())
            .select_from(OPERATIONAL_EVENTS)
            .where(OPERATIONAL_EVENTS.c.run_id == run_id)
        )
        return int((await session.execute(statement)).scalar_one())


# --- Camera, recording and inventory identity ------------------------------------------------


@pytest.mark.skipif(not G421_CONFIG.is_file(), reason="Otabek's G421 config is not present")
def test_legacy_camera_file_with_alias_manifest_and_geometry(
    database_url: str, tmp_path: Path
) -> None:
    run_id = "syn_s8b_alias"
    events = read_table_events_jsonl(
        write(tmp_path / "e.jsonl", producer_lines(run_id, "cam_g421", "dismissed"))
    )
    config = read_camera_config(G421_CONFIG)
    kwargs: dict[str, Any] = {
        "inventories": [config],
        "manifest": manifest(run_id),
        "create_run": True,
    }

    assert run_async(do_import(database_url, run_id, events, **kwargs)) == "LegacyCameraIdError"
    assert run_async(count_events(database_url, run_id)) == 0

    aliases = {"cam_g421": "G421"}
    first = run_async(do_import(database_url, run_id, events, aliases=aliases, **kwargs))
    again = run_async(do_import(database_url, run_id, events, aliases=aliases, **kwargs))
    assert (first.inserted, again.inserted, again.duplicates) == (5, 0, 5)

    settings = Settings(app_env="test", log_level="WARNING", database_url=SecretStr(database_url))
    with TestClient(create_app(settings)) as client:
        base = f"/api/v1/runs/{run_id}"
        stored = client.get(f"{base}/events", params={"limit": 50}).json()["items"]
        assert {e["camera_id"] for e in stored} == {"G421"}
        assert {e["producer_camera_id"] for e in stored} == {"cam_g421"}
        assert "c_T03_100000" in {e["event_id"] for e in stored}  # ids unchanged
        tables = client.get(f"{base}/analytics/tables", params={"as_of_ms": 200_000}).json()
        by_id = {t["table_id"]: t for t in tables["tables"]}
        assert by_id["T03"]["table_outline"] is not None
        assert len(by_id["T03"]["seat_zones"]) == 2
        assert by_id["T06"]["dirty_monitoring"] == "disabled_in_config"
        assert by_id["T03"]["dirty_monitoring"] == "disabled"
        incident = client.get(f"{base}/analytics/incidents", params={"as_of_ms": 200_000}).json()
        found = incident["incidents"][0]
        assert (found["status"], found["camera_verified"]) == ("dismissed", False)
        assert incident["performance"]["resolved_incidents"] == 0


async def add_visitor_media(url: str, run_id: str) -> None:
    async with Database.create(url) as database, database.session() as session:
        await RunService(session).create_run(NewRun(run_id=run_id, mode=RunMode.RECORDED))
        async with session.begin():
            await VisitorStreamRepository(session).add_media(
                run_id,
                RunMedia(
                    camera_id="G421",
                    media_id=MAIN,
                    duration_ms=300_000,
                    duration_verified=True,
                    offset_ms=0,
                    coverage_start_ms=0,
                    coverage_end_ms=300_000,
                    frame_count=9001,
                    nominal_fps=30.0,
                    source={"kind": "synthetic_test"},
                ),
            )


def test_recording_mismatch_is_refused_before_anything_is_stored(
    database_url: str, tmp_path: Path
) -> None:
    run_id = "syn_s8b_media"
    run_async(add_visitor_media(database_url, run_id))
    events = read_table_events_jsonl(
        write(tmp_path / "e.jsonl", producer_lines(run_id, "G421", "none"))
    )
    other = manifest(run_id, CAL, SHA_CAL, 9002)

    assert run_async(do_import(database_url, run_id, events)) == "RecordingMismatchError"
    assert run_async(do_import(database_url, run_id, events, manifest=other)) == (
        "RecordingMismatchError"
    )
    assert run_async(count_events(database_url, run_id)) == 0
    result = run_async(do_import(database_url, run_id, events, manifest=manifest(run_id)))
    assert result.inserted == 3


async def legacy_inventory_run(url: str, run_id: str) -> None:
    legacy = CameraInventory(
        camera_id="G421",
        source="g421_1720_cafe_lobby.json",
        tables=tuple(InventoryTable(table_id=f"T0{i}") for i in range(1, 8)),
    )
    metadata = {
        INVENTORY_METADATA_KEY: {
            "G421": legacy.model_dump(mode="json", exclude={"camera_id"}, exclude_none=True)
        }
    }
    # The exact shape stored before Stage 8B: no monitor_dirty and no geometry keys.
    for table in metadata[INVENTORY_METADATA_KEY]["G421"]["tables"]:
        table.pop("monitor_dirty")
    async with Database.create(url) as database, database.session() as session:
        await RunService(session).create_run(
            NewRun(run_id=run_id, mode=RunMode.RECORDED, metadata=metadata)  # type: ignore[arg-type]
        )


@pytest.mark.skipif(not G421_CONFIG.is_file(), reason="Otabek's G421 config is not present")
def test_inventory_stored_before_8b_still_matches_its_config(
    database_url: str, tmp_path: Path
) -> None:
    """Zone/seat fields of that legacy copy are all null, so a config that sets them is a
    mismatch; the test proves geometry alone never causes one."""
    run_id = "syn_s8b_legacy_inventory"
    run_async(legacy_inventory_run(database_url, run_id))
    config = read_camera_config(G421_CONFIG)
    stripped = config.model_copy(
        update={
            "camera_id": "G421",
            "tables": tuple(
                InventoryTable(
                    table_id=t.table_id,
                    table_outline=t.table_outline,
                    seat_zones=t.seat_zones,
                )
                for t in config.tables
            ),
        }
    )
    events = read_table_events_jsonl(
        write(tmp_path / "e.jsonl", producer_lines(run_id, "G421", "none"))
    )
    result = run_async(do_import(database_url, run_id, events, inventories=[stripped]))
    assert result.inserted == 3


# --- Workflow over HTTP ----------------------------------------------------------------------


@pytest.fixture
def http(database_url: str) -> Iterator[tuple[TestClient, TestClient]]:
    settings = Settings(
        app_env="test",
        log_level="WARNING",
        database_url=SecretStr(database_url),
        enable_stage_5b2=True,
        cleaning_verification_grace_ms=30_000,
    )
    with TestClient(create_app(settings)) as a, TestClient(create_app(settings)) as b:
        yield a, b


async def seed(url: str, run_id: str, ending: str, tmp_path: Path) -> None:
    path = write(tmp_path / f"{run_id}.jsonl", producer_lines(run_id, "G421", ending))
    events = read_table_events_jsonl(path)
    async with Database.create(url) as database, database.session() as session:
        await import_table_run(session, run_id, events, source_name=str(path), create_run=True)
        await ReplayService(session).open_session(run_id, session_id="s8b")


def action(kind: str, ts: int, actor: str, key: str) -> dict[str, Any]:
    return {
        "session_id": "s8b",
        "camera_id": "G421",
        "action_type": kind,
        "actor_id": actor,
        "recording_ts_ms": ts,
        "idempotency_key": key,
    }


def test_monitoring_disabled_during_an_assignment_is_never_a_cleaning(
    database_url: str, tmp_path: Path, http: tuple[TestClient, TestClient]
) -> None:
    run_id = "syn_s8b_dismissed"
    run_async(seed(database_url, run_id, "dismissed", tmp_path))
    staff, manager = http
    url = f"/api/v1/runs/{run_id}/incidents/{INC}/actions"

    assert staff.post(url, json=action("acknowledge", 105_000, "staff-A", "c1")).status_code == 201
    late = staff.post(url, json=action("staff_completed", 131_000, "staff-A", "d1"))
    assert late.status_code == 409
    assert late.json()["error"]["details"]["reason"] == "monitoring_disabled"

    board = manager.get(
        f"/api/v1/runs/{run_id}/replay-sessions/s8b/incidents", params={"as_of_ms": 200_000}
    ).json()
    row = board["incidents"][0]
    assert row["staff_status"] == "dismissed"
    assert row["verification"]["status"] == "monitoring_disabled"
    assert row["incident"]["status"] == "dismissed"
    assert row["incident"]["camera_verified"] is False
    assert board["active_assignments"] == []
    workflow = board["workflow"]
    assert workflow["monitoring_disabled"] == 1
    assert workflow["alert_to_ready"]["count"] == 0
    assert workflow["completions"]["camera_only"] == 0
    # Rewind: before the dismissal the assignment is active again.
    before = manager.get(
        f"/api/v1/runs/{run_id}/replay-sessions/s8b/incidents", params={"as_of_ms": 125_000}
    ).json()
    assert before["incidents"][0]["staff_status"] == "assigned"
    assert before["active_assignments"][0]["actor_id"] == "staff-A"


def test_reoccupation_ends_the_assignment_and_refuses_later_actions(
    database_url: str, tmp_path: Path, http: tuple[TestClient, TestClient]
) -> None:
    run_id = "syn_s8b_reoccupied"
    run_async(seed(database_url, run_id, "reoccupied", tmp_path))
    staff, manager = http
    url = f"/api/v1/runs/{run_id}/incidents/{INC}/actions"

    assert staff.post(url, json=action("acknowledge", 105_000, "staff-A", "c1")).status_code == 201
    for kind in ("staff_completed", "still_in_use"):
        refused = staff.post(url, json=action(kind, 121_000, "staff-A", f"k-{kind}"))
        assert refused.status_code == 409
        assert refused.json()["error"]["details"]["reason"] == "reoccupied"
    row = manager.get(
        f"/api/v1/runs/{run_id}/replay-sessions/s8b/incidents", params={"as_of_ms": 130_000}
    ).json()["incidents"][0]
    assert (row["staff_status"], row["assignment_active"]) == ("reoccupied", False)
    assert row["incident"]["status"] == "review"


async def claim(url: str, run_id: str, actor: str) -> Any:
    request = ActionRequest(
        session_id="s8b",
        camera_id="G421",
        action_type="acknowledge",
        actor_id=actor,
        recording_ts_ms=105_000,
        idempotency_key=f"claim-{actor}",
    )
    async with Database.create(url) as database, database.session() as session:
        try:
            return await ReplayService(session).apply_action(run_id, INC, request)
        except InvalidIncidentActionError as exc:
            return exc.reason


async def compete(url: str, run_id: str, actors: list[str]) -> list[Any]:
    return list(await asyncio.gather(*(claim(url, run_id, a) for a in actors)))


def test_concurrent_claims_by_different_employees_store_one(
    database_url: str, tmp_path: Path
) -> None:
    run_id = "syn_s8b_race"
    run_async(seed(database_url, run_id, "none", tmp_path))

    results = run_async(compete(database_url, run_id, [f"staff-{i}" for i in range(6)]))

    assert sum(not isinstance(r, str) for r in results) == 1
    assert sorted(r for r in results if isinstance(r, str)) == ["already_claimed"] * 5

    async def stored() -> int:
        async with Database.create(database_url) as db, db.session() as session, session.begin():
            statement = select(func.count()).select_from(INCIDENT_ACTIONS)
            return int((await session.execute(statement)).scalar_one())

    assert run_async(stored()) == 1


# --- Synchronized table and visitor data in one verified run ---------------------------------


async def visitor_run(url: str, run_id: str, *, media: bool) -> None:
    """A visitor run on G421: one entry event, optionally with verified media (synthetic)."""
    from delever_visitors.application.event_ingestion import EventIngestionService
    from delever_visitors.domain.events import parse_event

    async with Database.create(url) as database, database.session() as session:
        await RunService(session).create_run(NewRun(run_id=run_id, mode=RunMode.RECORDED))
        entry = parse_event(
            {
                "event_id": "v_syn_entry",
                "run_id": run_id,
                "camera_id": "G421",
                "ts_ms": 50_000,
                "type": "entered",
                "source": "visitor_pipeline",
                "track_id": "G421-1",
                "zone_id": "right_door",
            }
        )
        await EventIngestionService(session).ingest(run_id, [entry])
        if media:
            async with session.begin():
                await VisitorStreamRepository(session).add_media(
                    run_id,
                    RunMedia(
                        camera_id="G421",
                        media_id=MAIN,
                        duration_ms=300_000,
                        duration_verified=True,
                        offset_ms=0,
                        coverage_start_ms=0,
                        coverage_end_ms=300_000,
                        frame_count=9001,
                        nominal_fps=30.0,
                        source={"kind": "synthetic_test"},
                    ),
                )


@pytest.mark.skipif(not G421_CONFIG.is_file(), reason="Otabek's G421 config is not present")
def test_verified_table_events_join_a_visitor_run_with_their_inventory(
    database_url: str, tmp_path: Path
) -> None:
    run_id = "syn_s8b_combined"
    run_async(visitor_run(database_url, run_id, media=True))
    events = read_table_events_jsonl(
        write(tmp_path / "e.jsonl", producer_lines(run_id, "G421", "none"))
    )
    config = read_camera_config(G421_CONFIG).model_copy(update={"camera_id": "G421"})

    # The visitor run has no inventory: attaching it needs the verified recording.
    assert run_async(do_import(database_url, run_id, events, inventories=[config])) == (
        "RecordingMismatchError"
    )
    first = run_async(
        do_import(database_url, run_id, events, inventories=[config], manifest=manifest(run_id))
    )
    again = run_async(
        do_import(database_url, run_id, events, inventories=[config], manifest=manifest(run_id))
    )
    assert (first.inserted, again.inserted) == (3, 0)

    settings = Settings(app_env="test", log_level="WARNING", database_url=SecretStr(database_url))
    with TestClient(create_app(settings)) as client:
        run = client.get(f"/api/v1/runs/{run_id}").json()
        assert run["metadata"]["table_recordings"]["G421"]["sha256"] == SHA_MAIN
        assert len(run["metadata"]["camera_inventory"]["G421"]["tables"]) == 7
        overview = client.get(f"/api/v1/runs/{run_id}/analytics/overview").json()
        assert overview["available_cameras"] == ["G421"]  # one camera, both producers
        visitors = client.get(f"/api/v1/runs/{run_id}/analytics/visitors").json()
        assert visitors["cameras"][0]["entries"] == 1
        tables = client.get(f"/api/v1/runs/{run_id}/analytics/tables").json()
        assert next(t for t in tables["tables"] if t["table_id"] == "T03")["table_outline"]


def test_visitor_data_without_verified_media_refuses_table_events(
    database_url: str, tmp_path: Path
) -> None:
    run_id = "syn_s8b_unverified"
    run_async(visitor_run(database_url, run_id, media=False))
    events = read_table_events_jsonl(
        write(tmp_path / "e.jsonl", producer_lines(run_id, "G421", "none"))
    )
    result = run_async(do_import(database_url, run_id, events, manifest=manifest(run_id)))
    assert result == "RecordingMismatchError"
    assert run_async(count_events(database_url, run_id)) == 1  # only the visitor event


async def legacy_correction(url: str, tmp_path: Path) -> Any:
    lines = [
        {"run_id": "syn_s8b_legacy_ts", "camera_id": "cam_g421", "table_id": "T01",
         "event_id": f"t_T01_{ts}", "ts_ms": ts, "type": "table_state", "state": state}
        for ts, state in ((67, "clear"), (29_067, "occupied"))
    ]  # fmt: skip
    events = read_table_events_jsonl(write(tmp_path / "legacy.jsonl", lines))
    async with Database.create(url) as database, database.session() as session:
        return await import_table_run(
            session,
            "syn_s8b_legacy_ts",
            events,
            source_name="legacy.jsonl",
            aliases={"cam_g421": "G421"},
            create_run=True,
            legacy_timeline_fps=30.0,
        )


def test_legacy_timeline_correction_is_stored_with_the_original_time(
    database_url: str, tmp_path: Path
) -> None:
    assert run_async(legacy_correction(database_url, tmp_path)).inserted == 2
    settings = Settings(app_env="test", log_level="WARNING", database_url=SecretStr(database_url))
    with TestClient(create_app(settings)) as client:
        items = client.get("/api/v1/runs/syn_s8b_legacy_ts/events").json()["items"]
    assert [(e["event_id"], e["ts_ms"], e["producer_ts_ms"]) for e in items] == [
        ("t_T01_67", 0, 67),
        ("t_T01_29067", 29_000, 29_067),
    ]
