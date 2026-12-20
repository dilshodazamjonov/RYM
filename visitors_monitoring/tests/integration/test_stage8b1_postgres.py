"""Stage 8B.1 MVP workflow against a real PostgreSQL test database.

The employee's "Mark as cleaned" closes the task (camera verification off, the
default). Covered here over HTTP with two independent clients sharing one replay
session, and through the service with concurrent connections:

* the demo1 scenario (Otabek's real sample, T04: alert 76 s; scripted presses at 80 s
  and 100 s): exact response, claim-to-completion and alert-to-completion figures;
  the camera resolution at 119 s neither duplicates nor overwrites the completion;
  rewinding restores the history; camera events and reads never change anything;
* conflicting presses by two employees and concurrent completions store one;
* a repeat alert for the same visit accepts no action, while a new occupancy and
  departure makes a new request (SYNTHETIC events, labelled `syn_*`).
"""

import asyncio
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import func, select

from delever_visitors.api.app import create_app
from delever_visitors.application.event_ingestion import EventIngestionService
from delever_visitors.application.replay import ReplayService
from delever_visitors.application.runs import RunService
from delever_visitors.application.table_import import import_table_events_jsonl
from delever_visitors.core.async_runner import run_async
from delever_visitors.core.settings import Settings
from delever_visitors.domain.actions import ActionRequest, InvalidIncidentActionError
from delever_visitors.domain.events import parse_event
from delever_visitors.domain.runs import NewRun, RunMode
from delever_visitors.infrastructure.database.engine import Database
from delever_visitors.infrastructure.database.models import INCIDENT_ACTIONS, OPERATIONAL_EVENTS

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]
SAMPLE = ROOT.parent / "unoccupied_tables" / "handoff" / "sample_table_events.jsonl"
INC = "inc_T04_76000_d086020f"
BASE = "/api/v1/runs/demo1"


async def seed_demo1(url: str) -> None:
    async with Database.create(url) as database, database.session() as session:
        await RunService(session).create_run(NewRun(run_id="demo1", mode=RunMode.RECORDED))
        await import_table_events_jsonl(session, "demo1", SAMPLE)
        await ReplayService(session).open_session("demo1", session_id="s81")


async def count(url: str, table: Any) -> int:
    async with Database.create(url) as database, database.session() as session, session.begin():
        return int((await session.execute(select(func.count()).select_from(table))).scalar_one())


@pytest.fixture
def demo(database_url: str) -> str:
    if not SAMPLE.is_file():
        pytest.skip("Otabek's sample missing")
    run_async(seed_demo1(database_url))
    return database_url


@pytest.fixture
def http(database_url: str) -> Iterator[tuple[TestClient, TestClient]]:
    # Default settings apart from the 5B.2 routes: camera verification stays off.
    settings = Settings(
        app_env="test",
        log_level="WARNING",
        database_url=SecretStr(database_url),
        enable_stage_5b2=True,
    )
    assert settings.enable_camera_verification is False
    with TestClient(create_app(settings)) as a, TestClient(create_app(settings)) as b:
        yield a, b


def body(kind: str, ts: int, actor: str, key: str, camera: str = "hall") -> dict[str, Any]:
    return {
        "session_id": "s81",
        "camera_id": camera,
        "action_type": kind,
        "actor_id": actor,
        "recording_ts_ms": ts,
        "idempotency_key": key,
    }


def board(client: TestClient, t: int, run: str = "demo1", camera: str = "hall") -> dict[str, Any]:
    response = client.get(
        f"/api/v1/runs/{run}/replay-sessions/s81/incidents",
        params={"as_of_ms": t, "camera_id": camera},
    )
    assert response.status_code == 200
    data: dict[str, Any] = response.json()
    return data


def reason(response: Any) -> str:
    assert response.status_code == 409, response.text
    return str(response.json()["error"]["details"]["reason"])


def test_demo1_manual_completion_closes_the_task_for_both_clients(
    demo: str, http: tuple[TestClient, TestClient]
) -> None:
    alice, bob = http
    events_before = run_async(count(demo, OPERATIONAL_EVENTS))
    url = f"{BASE}/incidents/{INC}/actions"

    assert alice.post(url, json=body("acknowledge", 80_000, "staff-A", "a1")).status_code == 201
    assert reason(bob.post(url, json=body("acknowledge", 81_000, "staff-B", "b1"))) == (
        "already_claimed"
    )
    assert reason(bob.post(url, json=body("staff_completed", 90_000, "staff-B", "b2"))) == (
        "not_assignee"
    )
    done = alice.post(url, json=body("staff_completed", 100_000, "staff-A", "a2"))
    assert done.status_code == 201
    assert done.json()["state"]["staff_status"] == "completed"
    assert done.json()["state"]["assignment_active"] is False
    retry = alice.post(url, json=body("staff_completed", 100_000, "staff-A", "a2"))
    assert (retry.status_code, retry.json()["replayed"]) == (200, True)
    assert reason(alice.post(url, json=body("staff_completed", 101_000, "staff-A", "a3"))) == (
        "already_completed"
    )

    # The other browser sees the completion at once, with the exact figures.
    at_100 = board(bob, 100_000)
    row = at_100["incidents"][0]
    assert at_100["camera_verification_enabled"] is False
    assert (row["staff_status"], row["verification"]["status"]) == ("completed", "not_required")
    assert row["completion"]["actor_id"] == "staff-A"
    assert row["completion"]["completed_at_ms"] == 100_000
    assert at_100["active_assignments"] == []
    w = at_100["workflow"]
    assert (w["outstanding"], w["completed"], w["closed_by_camera"]) == (0, 1, 0)
    assert w["alert_to_claim"]["mean_ms"] == 4_000
    assert w["assignment_to_completion"]["mean_ms"] == 20_000
    assert w["alert_to_completion"]["mean_ms"] == 24_000
    assert [
        (a["actor_id"], a["completed"], a["actor_verified"]) for a in w["completions_by_actor"]
    ] == [("staff-A", 1, False)]

    # The camera resolution at 119 s is kept as a camera fact and changes nothing else.
    after = board(bob, 150_000)
    row = after["incidents"][0]
    assert (row["incident"]["status"], row["incident"]["resolved_at_ms"]) == ("resolved", 119_000)
    assert row["staff_status"] == "completed"
    assert (after["workflow"]["completed"], after["workflow"]["closed_by_camera"]) == (1, 0)
    assert after["workflow"]["alert_to_completion"]["count"] == 1
    assert reason(bob.post(url, json=body("still_in_use", 130_000, "staff-B", "b3"))) == (
        "already_completed"
    )

    # Rewinding restores the history; nothing is deleted.
    assert board(alice, 90_000)["incidents"][0]["staff_status"] == "assigned"
    assert board(alice, 79_000)["incidents"][0]["staff_status"] == "open_unassigned"
    assert board(alice, 70_000)["incidents"] == []
    assert board(alice, 200_000)["incidents"][0]["staff_status"] == "completed"

    # Persistence: a fresh client (a reloaded browser) reads the same state.
    settings = Settings(
        app_env="test", log_level="WARNING", database_url=SecretStr(demo), enable_stage_5b2=True
    )
    with TestClient(create_app(settings)) as reloaded:
        assert board(reloaded, 150_000)["workflow"]["completed"] == 1
    assert run_async(count(demo, OPERATIONAL_EVENTS)) == events_before
    assert run_async(count(demo, INCIDENT_ACTIONS)) == 2
    plain = alice.get(f"{BASE}/analytics/incidents", params={"as_of_ms": 150_000}).json()
    assert "completion" not in str(plain)  # ordinary analytics never include staff actions


async def complete(url: str, key: str) -> Any:
    request = ActionRequest(
        session_id="s81",
        camera_id="hall",
        action_type="staff_completed",
        actor_id="staff-A",
        recording_ts_ms=100_000,
        idempotency_key=key,
    )
    async with Database.create(url) as database, database.session() as session:
        try:
            return await ReplayService(session).apply_action("demo1", INC, request)
        except InvalidIncidentActionError as exc:
            return exc.reason


def test_concurrent_completions_store_exactly_one(demo: str) -> None:
    claim = ActionRequest(
        session_id="s81",
        camera_id="hall",
        action_type="acknowledge",
        actor_id="staff-A",
        recording_ts_ms=80_000,
        idempotency_key="claim",
    )

    async def setup() -> None:
        async with Database.create(demo) as database, database.session() as session:
            await ReplayService(session).apply_action("demo1", INC, claim)

    async def race() -> list[Any]:
        return list(await asyncio.gather(*(complete(demo, f"done-{i}") for i in range(6))))

    run_async(setup())
    results = run_async(race())
    assert sum(not isinstance(r, str) for r in results) == 1
    assert sorted(r for r in results if isinstance(r, str)) == ["already_completed"] * 5
    assert run_async(count(demo, INCIDENT_ACTIONS)) == 2


# --- Repeat alert (same visit) vs a new occupancy cycle (SYNTHETIC) ---------------------------


def syn(run: str, kind: str, ts: int, inc: str | None = None, **extra: Any) -> Any:
    data: dict[str, Any] = {
        "event_id": f"syn_{run}_{kind}_{ts}",
        "run_id": run,
        "camera_id": "G421",
        "ts_ms": ts,
        "type": kind,
        "source": "table_pipeline",
        "table_id": "T04",
        **extra,
    }
    if kind != "table_state":
        data["incident_id"] = inc
        data["duration_ms"] = 1000
    if kind == "cleaning_resolved":
        data["reason"] = "sustained_clear_verified"
    return parse_event(data)


def cycle(run: str, *, new_visit: bool) -> list[Any]:
    first = [
        syn(run, "table_state", 2_000, state="occupied"),
        syn(run, "table_state", 31_000, state="dirty"),
        syn(run, "cleaning_opened", 76_000, inc=f"inc_{run}_a"),
    ]
    if new_visit:
        rest = [
            syn(run, "cleaning_resolved", 119_000, inc=f"inc_{run}_a"),
            syn(run, "table_state", 119_000, state="clear"),
            syn(run, "table_state", 130_000, state="occupied"),
            syn(run, "table_state", 200_000, state="dirty"),
            syn(run, "cleaning_opened", 260_000, inc=f"inc_{run}_b"),
        ]
    else:
        rest = [
            syn(run, "table_state", 105_000, state="unknown", reason="camera_dropout"),
            syn(run, "table_state", 110_000, state="dirty"),
            syn(run, "cleaning_opened", 170_000, inc=f"inc_{run}_b"),
        ]
    return [*first, *rest]


async def seed_cycle(url: str, run: str, *, new_visit: bool) -> None:
    async with Database.create(url) as database, database.session() as session:
        await RunService(session).create_run(NewRun(run_id=run, mode=RunMode.RECORDED))
        await EventIngestionService(session).ingest(run, cycle(run, new_visit=new_visit))
        await ReplayService(session).open_session(run, session_id="s81")


@pytest.mark.parametrize("new_visit", [False, True], ids=["same_visit", "new_visit"])
def test_repeat_alert_vs_new_cycle_over_http(
    database_url: str, http: tuple[TestClient, TestClient], new_visit: bool
) -> None:
    run = "syn_s8b1_new" if new_visit else "syn_s8b1_repeat"
    run_async(seed_cycle(database_url, run, new_visit=new_visit))
    alice, bob = http
    first = f"/api/v1/runs/{run}/incidents/inc_{run}_a/actions"
    second = f"/api/v1/runs/{run}/incidents/inc_{run}_b/actions"
    assert (
        alice.post(first, json=body("acknowledge", 80_000, "staff-A", "a1", "G421")).status_code
        == 201
    )
    assert (
        alice.post(
            first, json=body("staff_completed", 100_000, "staff-A", "a2", "G421")
        ).status_code
        == 201
    )
    at = 265_000 if new_visit else 175_000
    seen = {r["incident"]["incident_id"]: r for r in board(bob, at, run, "G421")["incidents"]}
    claim_b = bob.post(second, json=body("acknowledge", at, "staff-B", "b1", "G421"))
    if new_visit:
        assert seen[f"inc_{run}_b"]["staff_status"] == "open_unassigned"
        assert claim_b.status_code == 201
        done_b = bob.post(
            second, json=body("staff_completed", at + 20_000, "staff-B", "b2", "G421")
        )
        assert done_b.status_code == 201
        w = board(alice, at + 20_000, run, "G421")["workflow"]
        assert (w["completed"], w["outstanding"], w["repeat_alerts"]) == (2, 0, 0)
        assert sorted((a["actor_id"], a["completed"]) for a in w["completions_by_actor"]) == [
            ("staff-A", 1),
            ("staff-B", 1),
        ]
    else:
        repeat = seen[f"inc_{run}_b"]
        assert repeat["staff_status"] == "repeat_alert"
        assert repeat["repeat_of"]["incident_id"] == f"inc_{run}_a"
        assert repeat["repeat_of"]["completed_at_ms"] == 100_000
        assert reason(claim_b) == "repeat_alert"
        w = board(alice, at, run, "G421")["workflow"]
        assert (w["completed"], w["outstanding"], w["repeat_alerts"]) == (1, 0, 1)
