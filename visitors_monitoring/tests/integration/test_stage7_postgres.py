"""Stage 7 cleaning workflow against a real PostgreSQL test database.

* Migration 0003 on a populated 0002 database: existing actions untouched, the new
  constraints enforced, downgrade removes only completions.
* "Mark as cleaned": assignment validation, idempotent retries, concurrent presses
  from independent connections, rewind, camera verification and review, camera
  resolution before completion, reads that never write, camera events unchanged.
* Two HTTP clients sharing a replay session with a configured grace period.

Uses Otabek's real sample (demo1, T04: dirty 31 s, alert 76 s, camera clear 119 s).

Stage 8B.1: these tests cover camera verification, now behind
`enable_camera_verification` (off by default), so they switch it on. The MVP default
is covered by test_stage8b1_postgres.py.
"""

import asyncio
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import func, select, text

from delever_visitors.api.app import create_app
from delever_visitors.application.replay import ReplayService
from delever_visitors.application.runs import RunService
from delever_visitors.application.table_import import import_table_events_jsonl
from delever_visitors.core.async_runner import run_async
from delever_visitors.core.settings import Settings
from delever_visitors.domain.actions import ActionRequest, InvalidIncidentActionError
from delever_visitors.domain.runs import NewRun, RunMode
from delever_visitors.infrastructure.database.engine import Database
from delever_visitors.infrastructure.database.models import INCIDENT_ACTIONS, OPERATIONAL_EVENTS

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]
SAMPLE = ROOT.parent / "unoccupied_tables" / "handoff" / "sample_table_events.jsonl"
INC = "inc_T04_76000_d086020f"
GRACE = 30_000


def req(ts: int, kind: str = "acknowledge", **kw: Any) -> ActionRequest:
    data: dict[str, Any] = {
        "session_id": "s7",
        "camera_id": "hall",
        "action_type": kind,
        "actor_id": "staff-A",
        "recording_ts_ms": ts,
        "idempotency_key": f"{kind}-{ts}",
        **kw,
    }
    return ActionRequest.model_validate(data)


async def seed(url: str) -> None:
    async with Database.create(url) as database, database.session() as session:
        await RunService(session).create_run(NewRun(run_id="demo1", mode=RunMode.RECORDED))
        await import_table_events_jsonl(session, "demo1", SAMPLE)
        await ReplayService(session).open_session("demo1", session_id="s7")


async def count(url: str, table: Any, where: Any = None) -> int:
    async with Database.create(url) as database, database.session() as session, session.begin():
        statement = select(func.count()).select_from(table)
        if where is not None:
            statement = statement.where(where)
        return int((await session.execute(statement)).scalar_one())


@pytest.fixture
def demo(database_url: str) -> str:
    if not SAMPLE.is_file():
        pytest.skip("Otabek's sample missing")
    run_async(seed(database_url))
    return database_url


async def apply(url: str, request: ActionRequest, grace: int = GRACE) -> Any:
    async with Database.create(url) as database, database.session() as session:
        try:
            return await ReplayService(
                session, verification_grace_ms=grace, camera_verification=True
            ).apply_action("demo1", INC, request)
        except InvalidIncidentActionError as exc:
            return exc.reason


async def states(url: str, *times: int) -> dict[int, Any]:
    out: dict[int, Any] = {}
    async with Database.create(url) as database, database.session() as session:
        service = ReplayService(session, verification_grace_ms=GRACE, camera_verification=True)
        for t in times:
            out[t] = await service.incident_state(
                "demo1", INC, session_id="s7", camera_id="hall", as_of_ms=t
            )
    return out


async def board(url: str, as_of: int) -> Any:
    async with Database.create(url) as database, database.session() as session:
        service = ReplayService(session, verification_grace_ms=GRACE, camera_verification=True)
        return await service.session_incidents("demo1", "s7", camera_id="hall", as_of_ms=as_of)


def test_mark_cleaned_flow_with_review_and_late_camera_verification(demo: str) -> None:
    events_before = run_async(count(demo, OPERATIONAL_EVENTS))
    assert run_async(apply(demo, req(85_000, "staff_completed"))) == "not_assigned"
    run_async(apply(demo, req(80_000)))
    assert run_async(apply(demo, req(85_000, "staff_completed", actor_id="staff-B"))) == (
        "not_assignee"
    )

    result, created = run_async(apply(demo, req(85_000, "staff_completed")))
    retry, retry_created = run_async(apply(demo, req(85_000, "staff_completed")))

    assert (created, retry_created, retry.replayed) == (True, False, True)
    assert result.action.verification_grace_ms == GRACE
    assert result.state.staff_status == "staff_completed"
    assert result.state.assignment_active is False
    seen = run_async(states(demo, 84_000, 100_000, 115_000, 119_000))
    assert seen[84_000].staff_status == "assigned"
    assert seen[84_000].hidden_later_actions == 1
    assert seen[100_000].verification.status == "pending"
    assert seen[100_000].verification.camera_state == "dirty"
    assert seen[115_000].staff_status == "verification_review"
    final = seen[119_000]
    assert final.staff_status == "resolved"
    assert final.verification.status == "verified"
    assert final.verification.review_since_ms == 115_000
    assert final.verification.completion_to_verification_ms == 34_000
    # Camera events are never changed, and reads wrote nothing.
    assert run_async(count(demo, OPERATIONAL_EVENTS)) == events_before
    assert run_async(count(demo, INCIDENT_ACTIONS)) == 2


def test_board_closes_assignment_and_reports_workflow(demo: str) -> None:
    run_async(apply(demo, req(80_000)))
    before = run_async(board(demo, 84_000))
    run_async(apply(demo, req(90_000, "staff_completed")))

    after = run_async(board(demo, 95_000))
    end = run_async(board(demo, 119_000))

    assert [a.actor_id for a in before.active_assignments] == ["staff-A"]
    assert after.active_assignments == []
    row = after.incidents[0]
    assert (row.staff_status, row.verification.status) == ("staff_completed", "pending")
    w = end.workflow
    assert w.alert_to_claim.median_ms == 4_000
    assert w.assignment_to_completion.median_ms == 10_000
    assert w.completion_to_verification.median_ms == 29_000
    assert w.dirty_to_ready.median_ms == 88_000
    assert w.completions.camera_verified_after_staff == 1
    assert w.verification_grace_ms == GRACE
    # The camera-event performance is unchanged by staff actions.
    assert end.performance.alert_to_resolution.median_ms == 43_000


def test_camera_resolution_before_completion_is_refused(demo: str) -> None:
    run_async(apply(demo, req(80_000)))

    assert run_async(apply(demo, req(119_000, "staff_completed"))) == "already_resolved"
    end = run_async(board(demo, 119_000))
    assert end.incidents[0].staff_status == "resolved"
    assert end.workflow.completions.camera_only == 1
    assert run_async(count(demo, INCIDENT_ACTIONS)) == 1


async def compete(url: str, requests: list[ActionRequest]) -> list[Any]:
    return list(await asyncio.gather(*(apply(url, r) for r in requests)))


def test_concurrent_mark_cleaned_presses_store_one_completion(demo: str) -> None:
    run_async(apply(demo, req(80_000)))
    presses = [req(85_000 + i, "staff_completed", idempotency_key=f"p{i}") for i in range(5)]

    results = run_async(compete(demo, presses))

    winners = [r for r in results if not isinstance(r, str)]
    assert len(winners) == 1
    assert sorted(r for r in results if isinstance(r, str)) == ["already_completed"] * 4
    done = INCIDENT_ACTIONS.c.action_type == "staff_completed"
    assert run_async(count(demo, INCIDENT_ACTIONS, done)) == 1
    retries = run_async(compete(demo, [req(95_000, "staff_completed", idempotency_key="r")] * 4))
    # A fresh key after the stored completion: refused, never a second row.
    assert all(r == "already_completed" for r in retries)
    assert run_async(count(demo, INCIDENT_ACTIONS, done)) == 1


def test_database_rejects_inconsistent_grace(demo: str) -> None:
    async def insert(action_type: str, grace: int | None) -> str:
        async with Database.create(demo) as database, database.engine.connect() as connection:
            try:
                await connection.execute(
                    text(
                        "INSERT INTO incident_actions (action_id, session_id, run_id, camera_id,"
                        " incident_id, table_id, action_type, actor_id, recording_ts_ms,"
                        " idempotency_key, request_fingerprint, verification_grace_ms) VALUES"
                        " (:id, 's7', 'demo1', 'hall', :inc, 'T04', :t, 'x', 90000, :id, 'f', :g)"
                    ),
                    {"id": f"bad-{action_type}-{grace}", "inc": INC, "t": action_type, "g": grace},
                )
            except Exception as exc:  # noqa: BLE001 - the constraint name is the assertion
                return str(exc.__cause__ or exc)
            return "inserted"

    assert "verification_grace_ms_valid" in run_async(insert("staff_completed", None))
    assert "verification_grace_ms_valid" in run_async(insert("acknowledge", 1000))
    assert "verification_grace_ms_valid" in run_async(insert("staff_completed", -1))
    assert "action_type_valid" in run_async(insert("delete_table", None))


# --- Migration 0003 on a populated 0002 database -------------------------------------------


def test_0003_upgrade_keeps_0002_actions_and_downgrade_drops_only_completions(
    alembic_config: Config, database_url: str
) -> None:
    if not SAMPLE.is_file():
        pytest.skip("Otabek's sample missing")
    command.downgrade(alembic_config, "0002")

    async def seed_0002() -> None:
        async with Database.create(database_url) as database, database.engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO analysis_runs (run_id, mode, status) VALUES"
                    " ('demo1', 'recorded', 'created')"
                )
            )
            await conn.execute(
                text("INSERT INTO replay_sessions (session_id, run_id) VALUES ('s7', 'demo1')")
            )
            await conn.execute(
                text(
                    "INSERT INTO incident_actions (action_id, session_id, run_id, camera_id,"
                    " incident_id, table_id, action_type, actor_id, recording_ts_ms,"
                    " idempotency_key, request_fingerprint) VALUES ('old', 's7', 'demo1',"
                    " 'hall', :inc, 'T04', 'acknowledge', 'staff-A', 80000, 'k', 'f')"
                ),
                {"inc": INC},
            )

    async def snapshot() -> list[Any]:
        async with Database.create(database_url) as database, database.engine.connect() as conn:
            rows = await conn.execute(
                text(
                    "SELECT action_id, action_type, actor_id, recording_ts_ms, created_at"
                    " FROM incident_actions ORDER BY action_id"
                )
            )
            return [tuple(r) for r in rows]

    run_async(seed_0002())
    before = run_async(snapshot())
    command.upgrade(alembic_config, "head")
    assert run_async(snapshot()) == before

    async def complete() -> None:
        async with Database.create(database_url) as database, database.session() as session:
            await import_table_events_jsonl(session, "demo1", SAMPLE)
            await ReplayService(session, camera_verification=True).apply_action(
                "demo1", INC, req(85_000, "staff_completed")
            )

    run_async(complete())
    assert len(run_async(snapshot())) == 2
    command.downgrade(alembic_config, "0002")
    assert run_async(snapshot()) == before
    command.upgrade(alembic_config, "head")
    assert run_async(snapshot()) == before


# --- HTTP: two clients, configured grace ----------------------------------------------------


@pytest.fixture
def http(database_url: str) -> Iterator[tuple[TestClient, TestClient]]:
    settings = Settings(
        app_env="test",
        log_level="WARNING",
        database_url=SecretStr(database_url),
        enable_stage_5b2=True,
        enable_camera_verification=True,
        cleaning_verification_grace_ms=20_000,
    )
    with TestClient(create_app(settings)) as a, TestClient(create_app(settings)) as b:
        yield a, b


def test_two_http_clients_see_completion_and_verification(
    demo: str, http: tuple[TestClient, TestClient]
) -> None:
    staff, manager = http
    base = "/api/v1/runs/demo1"
    body = {
        "session_id": "s7",
        "camera_id": "hall",
        "actor_id": "staff-A",
        "recording_ts_ms": 80_000,
        "action_type": "acknowledge",
        "idempotency_key": "claim-1",
    }
    assert staff.post(f"{base}/incidents/{INC}/actions", json=body).status_code == 201
    done = {**body, "action_type": "staff_completed", "recording_ts_ms": 90_000}
    first = staff.post(f"{base}/incidents/{INC}/actions", json={**done, "idempotency_key": "d1"})
    again = staff.post(f"{base}/incidents/{INC}/actions", json={**done, "idempotency_key": "d1"})
    other = manager.post(
        f"{base}/incidents/{INC}/actions",
        json={**done, "actor_id": "staff-B", "idempotency_key": "d2"},
    )

    def seen(t: int) -> dict[str, Any]:
        response = manager.get(
            f"{base}/replay-sessions/s7/incidents", params={"as_of_ms": t, "camera_id": "hall"}
        )
        assert response.status_code == 200
        body: dict[str, Any] = response.json()
        return body

    assert (first.status_code, again.status_code, other.status_code) == (201, 200, 409)
    assert other.json()["error"]["details"]["reason"] == "already_completed"
    assert first.json()["action"]["verification_grace_ms"] == 20_000
    at_100 = seen(100_000)
    row = at_100["incidents"][0]
    assert (row["staff_status"], row["verification"]["status"]) == ("staff_completed", "pending")
    assert row["completion"]["verification_due_at_ms"] == 110_000
    assert at_100["active_assignments"] == []
    assert seen(110_000)["incidents"][0]["staff_status"] == "verification_review"
    end = seen(119_000)
    assert end["incidents"][0]["verification"]["review_since_ms"] == 110_000
    assert end["workflow"]["completions"]["camera_verified_after_staff"] == 1
    assert seen(85_000)["incidents"][0]["staff_status"] == "assigned"  # rewind
    plain = manager.get(f"{base}/analytics/incidents", params={"as_of_ms": 119_000}).json()
    assert "completion" not in str(plain)  # ordinary analytics never include staff actions


# --- Heatmap: located time per zone (Part A) ------------------------------------------------

SYN = ROOT / "tests" / "fixtures" / "analytics" / "syn_streams_s5b2" / "G901"


def test_heatmap_zone_located_time_matches_an_independent_sum(
    database_url: str, tmp_path: Path
) -> None:
    import json
    import shutil

    from delever_visitors.application.visitor_analytics import VisitorAnalyticsService
    from delever_visitors.application.visitor_import import import_visitor_bundle
    from delever_visitors.integrations.visitor_streams_jsonl import read_visitor_bundle

    target = tmp_path / "syn_streams_s5b2" / "G901"
    shutil.copytree(SYN, target)
    # The shared fixture has no zone tags; tag this temporary copy only (SYNTHETIC):
    # every bin left of x = 0.5 is "counter", every bin right of it "queue" and "lounge".
    spatial = target / "spatial_observations.jsonl"
    tagged = []
    for line in spatial.read_text().splitlines():
        record = json.loads(line)
        record["zones"] = ["counter"] if record["x"] < 0.5 else ["lounge", "queue"]
        tagged.append(json.dumps(record, separators=(",", ":")))
    spatial.write_text("\n".join(tagged) + "\n")
    bundle = read_visitor_bundle(
        target / "events.jsonl", expected_run_id="syn_streams_s5b2", project_root=ROOT
    )
    as_of = 30_000
    expected: dict[str, int] = {}
    for line in (target / "spatial_observations.jsonl").read_text().splitlines():
        record = json.loads(line)
        if record["bin_end_ts_ms"] <= as_of:
            for zone in record["zones"]:
                expected[zone] = expected.get(zone, 0) + record["weight_ms"]

    async def scenario() -> Any:
        async with Database.create(database_url) as database, database.session() as session:
            await RunService(session).create_run(
                NewRun(run_id="syn_streams_s5b2", mode=RunMode.RECORDED)
            )
            await import_visitor_bundle(session, bundle)
        async with Database.create(database_url) as database, database.session() as session:
            return await VisitorAnalyticsService(session).heatmap(
                "syn_streams_s5b2", as_of_ms=as_of
            )

    heat = run_async(scenario())

    assert expected  # the synthetic fixture tags zones
    assert heat.zone_located_person_seconds == {z: ms / 1000 for z, ms in expected.items()}
    assert heat.mass_check["equal"] is True
