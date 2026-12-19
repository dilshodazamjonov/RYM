"""Stage 5B.2 against a real PostgreSQL test database.

* Replay sessions and incident actions: validity, idempotent retries, competing
  claims from independent connections at the same time, rewind, review, audit.
* Stage 4B bundle import: idempotency, streams added to an event-only run, conflict
  rollback, missing optional streams, verified media duration.
* Stream analytics through the service and over HTTP (feature switch on).
"""

import asyncio
import json
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import func, select

from delever_visitors.api.app import create_app
from delever_visitors.application.replay import ReplayService
from delever_visitors.application.runs import RunService
from delever_visitors.application.table_import import import_table_events_jsonl
from delever_visitors.application.visitor_analytics import VisitorAnalyticsService
from delever_visitors.application.visitor_import import (
    VisitorStreamConflictError,
    import_visitor_bundle,
    import_visitor_events_jsonl,
)
from delever_visitors.core.async_runner import run_async
from delever_visitors.core.errors import RunNotWritableError
from delever_visitors.core.settings import Settings
from delever_visitors.domain.actions import (
    ActionRequest,
    IdempotencyConflictError,
    IncidentCameraMismatchError,
    IncidentNotFoundError,
    InvalidIncidentActionError,
    ReplaySessionNotFoundError,
)
from delever_visitors.domain.analytics.errors import CameraSelectionRequiredError
from delever_visitors.domain.media import RunMedia, RunMediaConflictError
from delever_visitors.domain.runs import NewRun, RunMode, RunStatus, RunUpdate
from delever_visitors.infrastructure.database.engine import Database
from delever_visitors.infrastructure.database.models import (
    INCIDENT_ACTIONS,
    OPERATIONAL_EVENTS,
    VISITOR_SESSIONS,
    VISITOR_SPATIAL_BINS,
)
from delever_visitors.integrations.visitor_streams_jsonl import read_visitor_bundle

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]
SAMPLE = ROOT.parent / "unoccupied_tables" / "handoff" / "sample_table_events.jsonl"
SYN = ROOT / "tests" / "fixtures" / "analytics" / "syn_streams_s5b2" / "G901"
SYN_RUN = "syn_streams_s5b2"
INC = "inc_T04_76000_d086020f"

requires_sample = pytest.mark.skipif(not SAMPLE.is_file(), reason="Otabek's sample missing")


def req(ts: int, kind: str = "acknowledge", **kw: Any) -> ActionRequest:
    data: dict[str, Any] = {
        "session_id": "s1",
        "camera_id": "hall",
        "action_type": kind,
        "actor_id": "staff-A",
        "recording_ts_ms": ts,
        "idempotency_key": f"{kind}-{ts}",
        **kw,
    }
    return ActionRequest.model_validate(data)


async def seed_demo(url: str) -> None:
    async with Database.create(url) as database, database.session() as session:
        await RunService(session).create_run(NewRun(run_id="demo1", mode=RunMode.RECORDED))
        await import_table_events_jsonl(session, "demo1", SAMPLE)
        await ReplayService(session).open_session("demo1", session_id="s1")


async def count(url: str, table: Any) -> int:
    async with Database.create(url) as database, database.session() as session, session.begin():
        return int((await session.execute(select(func.count()).select_from(table))).scalar_one())


@pytest.fixture
def demo(database_url: str) -> str:
    if not SAMPLE.is_file():
        pytest.skip("Otabek's sample missing")
    run_async(seed_demo(database_url))
    return database_url


# --- Actions ---------------------------------------------------------------------------------


async def claim_flow(url: str) -> dict[str | int, Any]:
    out: dict[str | int, Any] = {}
    async with Database.create(url) as database, database.session() as session:
        service = ReplayService(session)
        with pytest.raises(InvalidIncidentActionError) as early:
            await service.apply_action("demo1", INC, req(75_999))
        out["early"] = early.value.reason
        out["first"] = await service.apply_action("demo1", INC, req(80_000))
        out["retry"] = await service.apply_action("demo1", INC, req(80_000))
        with pytest.raises(IdempotencyConflictError):
            await service.apply_action("demo1", INC, req(80_000, actor_id="staff-Z"))
        for t in (79_000, 90_000, 119_000):
            out[t] = await service.incident_state(
                "demo1", INC, session_id="s1", camera_id="hall", as_of_ms=t
            )
        with pytest.raises(InvalidIncidentActionError) as late:
            await service.apply_action("demo1", INC, req(119_000, "still_in_use"))
        out["late"] = late.value.reason
        board = await service.session_incidents("demo1", "s1", as_of_ms=90_000)
        out["board"] = board
    return out


def test_claim_retry_rewind_and_resolution(demo: str) -> None:
    out = run_async(claim_flow(demo))

    assert out["early"] == "not_open"
    first, created = out["first"]
    retry, retry_created = out["retry"]
    assert (created, retry_created, retry.replayed) == (True, False, True)
    assert retry.action == first.action  # same action_id, created_at, everything
    assert first.action.table_id == "T04"
    assert first.action.actor_verified is False
    assert out[79_000].staff_status == "open_unassigned"
    assert out[79_000].hidden_later_actions == 1
    assert out[90_000].staff_status == "assigned"
    assert out[90_000].elapsed_since_open_ms == 14_000
    assert out[119_000].staff_status == "resolved"
    assert out["late"] == "already_resolved"
    board_row = out["board"].incidents[0]
    assert (board_row.staff_status, board_row.assignment.actor_id) == ("assigned", "staff-A")
    assert run_async(count(demo, INCIDENT_ACTIONS)) == 1


async def compete(url: str, requests: list[ActionRequest]) -> list[Any]:
    async def one(request: ActionRequest) -> Any:
        # Independent engine and connection per client.
        async with Database.create(url) as database, database.session() as session:
            try:
                return await ReplayService(session).apply_action("demo1", INC, request)
            except InvalidIncidentActionError as exc:
                return exc.reason

    return list(await asyncio.gather(*(one(r) for r in requests)))


def test_competing_claims_have_exactly_one_winner(demo: str) -> None:
    requests = [req(80_000 + i, actor_id=f"staff-{i}", idempotency_key=f"k{i}") for i in range(6)]

    results = run_async(compete(demo, requests))

    winners = [r for r in results if not isinstance(r, str)]
    assert len(winners) == 1
    assert sorted(r for r in results if isinstance(r, str)) == ["already_claimed"] * 5
    assert run_async(count(demo, INCIDENT_ACTIONS)) == 1


def test_concurrent_identical_retries_store_one_action(demo: str) -> None:
    results = run_async(compete(demo, [req(80_000)] * 5))

    assert all(not isinstance(r, str) for r in results)
    assert sum(created for _, created in results) == 1
    assert len({result.action.action_id for result, _ in results}) == 1
    assert run_async(count(demo, INCIDENT_ACTIONS)) == 1


async def review_and_errors(url: str) -> dict[str | int, Any]:
    out: dict[str | int, Any] = {}
    async with Database.create(url) as database, database.session() as session:
        service = ReplayService(session)
        out["review"], _ = await service.apply_action("demo1", INC, req(85_000, "still_in_use"))
        with pytest.raises(InvalidIncidentActionError) as order:
            await service.apply_action("demo1", INC, req(82_000))
        out["order"] = order.value.reason
        with pytest.raises(IncidentCameraMismatchError):
            await service.apply_action("demo1", INC, req(90_000, camera_id="door"))
        with pytest.raises(IncidentNotFoundError):
            await service.apply_action("demo1", "inc_nope", req(90_000))
        with pytest.raises(ReplaySessionNotFoundError):
            await service.apply_action("demo1", INC, req(90_000, session_id="ghost"))
        fresh, created = await service.open_session("demo1")
        _reloaded, again = await service.open_session("demo1", session_id="s1")
        out["fresh_board"] = await service.session_incidents(
            "demo1", fresh.session_id, as_of_ms=90_000
        )
        out["s1_board"] = await service.session_incidents("demo1", "s1", as_of_ms=90_000)
        out["created"] = (created, again)
    return out


def test_review_separately_and_invalid_requests(demo: str) -> None:
    out = run_async(review_and_errors(demo))

    assert out["review"].state.staff_status == "review_requested"
    assert out["order"] == "out_of_order"
    assert out["created"] == (True, False)
    assert out["fresh_board"].incidents[0].staff_status == "open_unassigned"
    assert out["s1_board"].incidents[0].staff_status == "review_requested"
    assert run_async(count(demo, INCIDENT_ACTIONS)) == 1


def test_reads_never_write_and_camera_events_stay_unchanged(demo: str) -> None:
    events_before = run_async(count(demo, OPERATIONAL_EVENTS))

    async def reads() -> None:
        async with Database.create(demo) as database, database.session() as session:
            service = ReplayService(session)
            for t in range(70_000, 125_000, 5_000):
                await service.session_incidents("demo1", "s1", as_of_ms=t)

    run_async(reads())
    assert run_async(count(demo, INCIDENT_ACTIONS)) == 0
    assert run_async(count(demo, OPERATIONAL_EVENTS)) == events_before


# --- Bundle import ---------------------------------------------------------------------------


@pytest.fixture
def syn_dir(tmp_path: Path) -> Path:
    target = tmp_path / SYN_RUN / "G901"
    shutil.copytree(SYN, target)
    return target


MEDIA = RunMedia(
    camera_id="G901",
    media_id="synthetic.avi",
    duration_ms=50_033,
    duration_verified=True,
    offset_ms=0,
    coverage_start_ms=0,
    coverage_end_ms=50_000,
    frame_count=1502,
    nominal_fps=30.0,
    source={"kind": "synthetic"},
)


async def import_dir(
    url: str, directory: Path, *, media: RunMedia | None = None, create: bool = True
) -> Any:
    bundle = read_visitor_bundle(
        directory / "events.jsonl", expected_run_id=SYN_RUN, project_root=ROOT
    )
    async with Database.create(url) as database, database.session() as session:
        return await import_visitor_bundle(session, bundle, media=media, create_run=create)


def test_bundle_import_is_idempotent_and_sets_verified_duration(
    database_url: str, syn_dir: Path
) -> None:
    first = run_async(import_dir(database_url, syn_dir, media=MEDIA))
    second = run_async(import_dir(database_url, syn_dir, media=MEDIA))

    assert first.events.inserted == 6
    assert first.run_duration_ms == 50_033
    assert {k: v.inserted for k, v in first.streams.items()} == {
        "sessions": 3,
        "zone_interactions": 4,
        "queue_samples": 43,
        "spatial_observations": 5,
    }
    assert second.events.inserted == 0
    assert all(v.inserted == 0 and v.status == "unchanged" for v in second.streams.values())
    assert second.media == "unchanged"
    other = MEDIA.model_copy(update={"duration_ms": 49_000})
    with pytest.raises(RunMediaConflictError):
        run_async(import_dir(database_url, syn_dir, media=other))


async def event_only_then_streams(url: str, directory: Path) -> tuple[Any, Any]:
    async with Database.create(url) as database, database.session() as session:
        await RunService(session).create_run(NewRun(run_id=SYN_RUN, mode=RunMode.RECORDED))
        events = await import_visitor_events_jsonl(session, SYN_RUN, directory / "events.jsonl")
    return events, await import_dir(url, directory, create=False)


def test_streams_can_be_added_to_an_event_only_run(database_url: str, syn_dir: Path) -> None:
    events, bundle = run_async(event_only_then_streams(database_url, syn_dir))

    assert events.inserted == 6
    assert bundle.events.inserted == 0
    assert bundle.events.duplicates == 6
    assert bundle.streams["sessions"].inserted == 3
    assert run_async(count(database_url, OPERATIONAL_EVENTS)) == 6


def test_conflicting_reimport_rolls_back_everything(database_url: str, syn_dir: Path) -> None:
    run_async(import_dir(database_url, syn_dir))
    sessions = syn_dir / "sessions.jsonl"
    lines = sessions.read_text().splitlines()
    lines[0] = json.dumps(json.loads(lines[0]) | {"journey": "entry>exit"})
    sessions.write_text("\n".join(lines) + "\n")
    events = syn_dir / "events.jsonl"
    extra = json.loads(events.read_text().splitlines()[0]) | {
        "event_id": "v_extra_1",
        "ts_ms": 45_000,
    }
    events.write_text(events.read_text() + json.dumps(extra) + "\n")

    with pytest.raises(VisitorStreamConflictError):
        run_async(import_dir(database_url, syn_dir, create=False))

    assert run_async(count(database_url, OPERATIONAL_EVENTS)) == 6  # the new event rolled back
    assert run_async(count(database_url, VISITOR_SESSIONS)) == 3


def test_missing_optional_stream_and_terminal_run(database_url: str, syn_dir: Path) -> None:
    (syn_dir / "spatial_observations.jsonl").unlink()
    result = run_async(import_dir(database_url, syn_dir))

    assert result.missing_streams == ("spatial_observations",)
    assert run_async(count(database_url, VISITOR_SPATIAL_BINS)) == 0

    async def close_and_retry() -> None:
        async with Database.create(database_url) as database, database.session() as session:
            await RunService(session).update_run(SYN_RUN, RunUpdate(status=RunStatus.COMPLETED))
        await import_dir(database_url, syn_dir, create=False)

    with pytest.raises(RunNotWritableError):
        run_async(close_and_retry())


# --- Stream analytics ------------------------------------------------------------------------


async def analytics(url: str) -> dict[str, Any]:
    async with Database.create(url) as database, database.session() as session:
        service = VisitorAnalyticsService(session)
        return {
            "queue": await service.queue(SYN_RUN, as_of_ms=50_000),
            "journeys_39": await service.journeys(SYN_RUN, as_of_ms=39_999),
            "journeys": await service.journeys(SYN_RUN),
            "heat": await service.heatmap(SYN_RUN, as_of_ms=4_500, grid_w=4, grid_h=4),
            "heat_end": await service.heatmap(SYN_RUN),
            "media": await service.media(SYN_RUN),
        }


def test_stream_analytics_from_postgres(database_url: str, syn_dir: Path) -> None:
    run_async(import_dir(database_url, syn_dir, media=MEDIA))
    out = run_async(analytics(database_url))

    zone = out["queue"].zones[0]
    assert (zone.gap_ms, zone.closing_samples_ignored, zone.queue_to_counter_transitions) == (
        9_000,
        1,
        1,
    )
    assert out["journeys_39"].journeys.completed_journeys == 0
    assert out["journeys"].timeline.as_of_ms == 50_033  # verified run duration
    assert out["journeys"].journeys.completed_journeys == 2
    heat = out["heat"]
    # Bins ending by 4500: 2000-3000 (x=y=1.0 -> last cell) and 3000-4000 (0,0).
    assert heat.cells[3][3] == 0.9
    assert heat.cells[0][0] == 1.0
    assert heat.mass_check["equal"] is True
    assert heat.included_until_ms == 4_000
    assert out["heat_end"].total_person_seconds == 3.5
    assert out["heat_end"].mass_check["eligible_weight_ms"] == 3_500
    run, media = out["media"]
    assert (run.duration_ms, media[0].media_id) == (50_033, "synthetic.avi")


async def two_cameras(url: str, directory: Path) -> None:
    await import_dir(url, directory)
    other = directory.parent / "G902"
    shutil.copytree(directory, other)
    for path in other.glob("*.json*"):
        path.write_text(path.read_text().replace('"G901', '"G902').replace("G901", "G902"))
    bundle = read_visitor_bundle(other / "events.jsonl", expected_run_id=SYN_RUN, project_root=ROOT)
    async with Database.create(url) as database, database.session() as session:
        await import_visitor_bundle(session, bundle)
    async with Database.create(url) as database, database.session() as session:
        await VisitorAnalyticsService(session).queue(SYN_RUN)


def test_cameras_are_never_merged(database_url: str, syn_dir: Path) -> None:
    with pytest.raises(CameraSelectionRequiredError):
        run_async(two_cameras(database_url, syn_dir))


# --- HTTP with the switch on ------------------------------------------------------------------


@pytest.fixture
def http(database_url: str) -> Iterator[tuple[TestClient, TestClient]]:
    settings = Settings(
        app_env="test",
        log_level="WARNING",
        database_url=SecretStr(database_url),
        enable_stage_5b2=True,
    )
    with TestClient(create_app(settings)) as a, TestClient(create_app(settings)) as b:
        yield a, b


@requires_sample
def test_two_http_clients_share_a_replay_session(
    demo: str, http: tuple[TestClient, TestClient]
) -> None:
    staff, manager = http
    base = "/api/v1/runs/demo1"
    body = {
        "session_id": "s1",
        "camera_id": "hall",
        "action_type": "acknowledge",
        "actor_id": "staff-A",
        "recording_ts_ms": 80_000,
        "idempotency_key": "press-1",
    }
    created = staff.post(f"{base}/incidents/{INC}/actions", json=body)
    retried = staff.post(f"{base}/incidents/{INC}/actions", json=body)
    competing = manager.post(
        f"{base}/incidents/{INC}/actions",
        json={**body, "actor_id": "staff-B", "idempotency_key": "press-2"},
    )
    seen = manager.get(f"{base}/replay-sessions/s1/incidents", params={"as_of_ms": 90_000})
    rewound = manager.get(
        f"{base}/incidents/{INC}/actions",
        params={"session_id": "s1", "camera_id": "hall", "as_of_ms": 79_000},
    )
    plain = manager.get(f"{base}/analytics/incidents", params={"as_of_ms": 90_000})
    bad_grid = manager.get(f"{base}/analytics/heatmap", params={"grid_w": 200})

    assert (created.status_code, retried.status_code, competing.status_code) == (201, 200, 409)
    assert competing.json()["error"]["details"]["reason"] == "already_claimed"
    row = seen.json()["incidents"][0]
    assert row["staff_status"] == "assigned"
    assert row["assignment"]["actor_id"] == "staff-A"
    assert row["incident"]["elapsed_since_open_ms"] == 14_000
    assert rewound.json()["staff_status"] == "open_unassigned"
    assert "assignment" not in json.dumps(plain.json())  # ordinary analytics unchanged
    assert bad_grid.status_code == 422
