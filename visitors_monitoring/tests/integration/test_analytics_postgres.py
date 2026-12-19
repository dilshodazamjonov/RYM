"""Stage 5B.1 against a real PostgreSQL test database.

* Importers (CLI entry points included): Otabek's sample with its camera
  inventory, Stage 4B-format visitor events, idempotency, conflicts with atomic
  rollback, wrong runs and terminal-run protection.
* Analytics service and HTTP endpoints reading the stored events at several
  recording instants, with a fixed number of SQL statements per request.
"""

import json
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import event

from delever_visitors.api.app import create_app
from delever_visitors.application.analytics import AnalyticsService
from delever_visitors.application.event_queries import EventQueryService
from delever_visitors.application.runs import RunService
from delever_visitors.application.visitor_import import import_visitor_events_jsonl
from delever_visitors.cli import import_table_events, import_visitor_events
from delever_visitors.core.async_runner import run_async
from delever_visitors.core.errors import (
    EventConflictError,
    ExternalEventFormatError,
    RunNotWritableError,
)
from delever_visitors.core.settings import ENV_PREFIX, Settings
from delever_visitors.domain.analytics.models import IncidentsAnalytics, RunOverview
from delever_visitors.domain.queries import EventQuery
from delever_visitors.domain.runs import NewRun, RunMode, RunStatus, RunUpdate
from delever_visitors.infrastructure.database.engine import Database

pytestmark = pytest.mark.integration

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
SAMPLE = REPOSITORY_ROOT / "unoccupied_tables" / "handoff" / "sample_table_events.jsonl"
CAMERA_CONFIG = REPOSITORY_ROOT / "unoccupied_tables" / "configs" / "sample_camera_hall.json"
FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "analytics" / "syn_visitors_s5b"
VISITOR_RUN = "syn_visitors_s5b"

requires_sample = pytest.mark.skipif(
    not (SAMPLE.is_file() and CAMERA_CONFIG.is_file()), reason="Otabek's handoff is not present"
)


def cli(
    module: Any, args: list[str], url: str, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> tuple[int, Any]:
    monkeypatch.setenv(f"{ENV_PREFIX}DATABASE_URL", url)
    code = module.main(args)
    out = capsys.readouterr()
    return code, json.loads(out.out) if code == 0 else out.err


@pytest.fixture
def visitor_dir(tmp_path: Path) -> Path:
    target = tmp_path / VISITOR_RUN / "G900"
    shutil.copytree(FIXTURES / "G900", target)
    return target


async def count_events(url: str, run_id: str) -> int:
    async with Database.create(url) as database, database.session() as session:
        page = await EventQueryService(session).list_events(run_id, EventQuery(limit=1000))
    return len(page.events)


# --- Table importer with inventory ----------------------------------------------------------


@requires_sample
def test_table_cli_with_camera_config_is_idempotent(
    database_url: str, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    args = [str(SAMPLE), "--run-id", "demo1", "--create-run", "--camera-config", str(CAMERA_CONFIG)]

    first = cli(import_table_events, args, database_url, monkeypatch, capsys)
    second = cli(import_table_events, args, database_url, monkeypatch, capsys)

    assert first == (0, {"run_id": "demo1", "received": 11, "inserted": 11, "duplicates": 0})
    assert second == (0, {"run_id": "demo1", "received": 11, "inserted": 0, "duplicates": 11})


@requires_sample
def test_existing_run_without_inventory_is_refused(
    database_url: str, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    plain = [str(SAMPLE), "--run-id", "demo1", "--create-run"]
    assert cli(import_table_events, plain, database_url, monkeypatch, capsys)[0] == 0

    code, err = cli(
        import_table_events,
        [*plain, "--camera-config", str(CAMERA_CONFIG)],
        database_url,
        monkeypatch,
        capsys,
    )

    assert code == 1
    assert "cannot change" in err


async def sample_analytics(url: str) -> dict[int, tuple[RunOverview, IncidentsAnalytics]]:
    results = {}
    async with Database.create(url) as database:
        for as_of in (0, 2_000, 31_000, 60_000, 75_999, 76_000, 90_000, 119_000, 120_000, 90_000):
            async with database.session() as session:
                service = AnalyticsService(session)
                overview = await service.overview("demo1", as_of_ms=as_of)
            async with database.session() as session:
                incidents = await AnalyticsService(session).incidents("demo1", as_of_ms=as_of)
            results[as_of] = (overview, incidents)
    return results


@requires_sample
def test_sample_analytics_from_postgres(
    database_url: str, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    args = [str(SAMPLE), "--run-id", "demo1", "--create-run", "--camera-config", str(CAMERA_CONFIG)]
    assert cli(import_table_events, args, database_url, monkeypatch, capsys)[0] == 0

    results = run_async(sample_analytics(database_url))

    at_0 = results[0][0]
    assert (at_0.tables.monitored_tables, at_0.tables.never_observed) == (3, 3)
    assert at_0.inventory.complete is True
    assert results[75_999][1].incidents == []
    opened = results[76_000][1].incidents
    assert [(i.table_id, i.status, i.elapsed_since_open_ms) for i in opened] == [("T04", "open", 0)]
    assert results[90_000][1].incidents[0].elapsed_since_open_ms == 14_000
    resolved = results[119_000][1].incidents[0]
    assert (resolved.status, resolved.alert_to_resolution_ms) == ("resolved", 43_000)
    assert (resolved.producer_open_duration_ms, resolved.producer_resolution_duration_ms) == (
        60_000,
        98_000,
    )
    assert results[119_000][0].tables.available == 3
    t04 = results[31_000][0]
    assert t04.attention[0].kind == "dirty_without_incident"


@requires_sample
def test_analytics_use_a_fixed_number_of_queries(
    database_url: str, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    args = [str(SAMPLE), "--run-id", "demo1", "--create-run"]
    assert cli(import_table_events, args, database_url, monkeypatch, capsys)[0] == 0
    statements: list[str] = []

    async def scenario() -> None:
        async with Database.create(database_url) as database:
            event.listen(
                database.engine.sync_engine,
                "before_cursor_execute",
                lambda *a: statements.append(a[2]),
            )
            async with database.session() as session:
                await AnalyticsService(session).overview("demo1", as_of_ms=90_000)

    run_async(scenario())
    data_statements = [s for s in statements if s.lstrip().upper().startswith("SELECT")]
    assert len(data_statements) == 3  # run, camera summary, events


# --- Visitor importer -----------------------------------------------------------------------


def test_visitor_cli_imports_and_deduplicates(
    database_url: str, visitor_dir: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    args = [str(visitor_dir / "events.jsonl"), "--run-id", VISITOR_RUN, "--create-run"]

    first = cli(import_visitor_events, args, database_url, monkeypatch, capsys)
    second = cli(import_visitor_events, args, database_url, monkeypatch, capsys)

    assert first == (0, {"run_id": VISITOR_RUN, "received": 10, "inserted": 10, "duplicates": 0})
    assert second == (0, {"run_id": VISITOR_RUN, "received": 10, "inserted": 0, "duplicates": 10})
    stored = (visitor_dir / "events.jsonl").read_text().splitlines()
    assert run_async(count_events(database_url, VISITOR_RUN)) == len(stored)


def test_visitor_cli_rejects_a_wrong_run(
    database_url: str, visitor_dir: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    args = [str(visitor_dir / "events.jsonl"), "--run-id", "other_run", "--create-run"]

    code, err = cli(import_visitor_events, args, database_url, monkeypatch, capsys)

    assert code == 1
    assert "report.json names run" in err


async def import_file(url: str, path: Path, *, create: bool = True) -> Any:
    async with Database.create(url) as database, database.session() as session:
        if create:
            await RunService(session).create_run(NewRun(run_id=VISITOR_RUN, mode=RunMode.RECORDED))
        return await import_visitor_events_jsonl(session, VISITOR_RUN, path)


def test_conflicting_visitor_import_rolls_back_atomically(
    database_url: str, visitor_dir: Path
) -> None:
    path = visitor_dir / "events.jsonl"
    original = path.read_text().splitlines()
    path.write_text("\n".join(original[:5]) + "\n")
    run_async(import_file(database_url, path))

    changed = json.loads(original[0])
    changed["zone_id"] = "door_b"  # same event_id, different content
    path.write_text("\n".join([*original[5:], json.dumps(changed)]) + "\n")
    with pytest.raises(EventConflictError):
        run_async(import_file(database_url, path, create=False))

    assert run_async(count_events(database_url, VISITOR_RUN)) == 5  # nothing new stored


def test_malformed_visitor_file_stores_nothing(database_url: str, visitor_dir: Path) -> None:
    path = visitor_dir / "events.jsonl"
    lines = path.read_text().splitlines()
    path.write_text("\n".join([*lines[:4], '{"broken": ', *lines[4:]]) + "\n")

    with pytest.raises(ExternalEventFormatError, match=r"events\.jsonl:5: invalid JSON"):
        run_async(import_file(database_url, path))

    assert run_async(count_events(database_url, VISITOR_RUN)) == 0


async def import_into_completed_run(url: str, path: Path) -> None:
    async with Database.create(url) as database, database.session() as session:
        runs = RunService(session)
        await runs.create_run(NewRun(run_id=VISITOR_RUN, mode=RunMode.RECORDED))
        await runs.update_run(VISITOR_RUN, RunUpdate(status=RunStatus.COMPLETED))
        await import_visitor_events_jsonl(session, VISITOR_RUN, path)


def test_terminal_runs_accept_no_visitor_events(database_url: str, visitor_dir: Path) -> None:
    with pytest.raises(RunNotWritableError):
        run_async(import_into_completed_run(database_url, visitor_dir / "events.jsonl"))


# --- HTTP with the real database ------------------------------------------------------------


@pytest.fixture
def http(database_url: str) -> Iterator[TestClient]:
    settings = Settings(app_env="test", log_level="WARNING", database_url=SecretStr(database_url))
    with TestClient(create_app(settings)) as client:
        yield client


@requires_sample
def test_http_endpoints_against_postgres(
    database_url: str,
    visitor_dir: Path,
    http: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    capsys: Any,
) -> None:
    table_args = [
        str(SAMPLE),
        "--run-id",
        "demo1",
        "--create-run",
        "--camera-config",
        str(CAMERA_CONFIG),
    ]
    assert cli(import_table_events, table_args, database_url, monkeypatch, capsys)[0] == 0
    visitor_args = [str(visitor_dir / "events.jsonl"), "--run-id", VISITOR_RUN, "--create-run"]
    assert cli(import_visitor_events, visitor_args, database_url, monkeypatch, capsys)[0] == 0

    tables = http.get("/api/v1/runs/demo1/analytics/tables", params={"as_of_ms": 90_000}).json()
    t04 = next(t for t in tables["tables"] if t["table_id"] == "T04")
    assert (t04["zone"], t04["seat_count"], t04["active_incident_id"]) == (
        "window",
        4,
        "inc_T04_76000_d086020f",
    )
    series = http.get(
        "/api/v1/runs/demo1/analytics/timeseries", params={"bucket_ms": 10_000}
    ).json()
    assert series["bucket_count"] == 12
    visitors = http.get(f"/api/v1/runs/{VISITOR_RUN}/analytics/visitors").json()
    g900 = visitors["cameras"][0]
    assert (g900["entries"], g900["exits"], g900["track_lost_events"]) == (4, 2, 1)
    assert (g900["cashier_visit_events"], g900["tracks_with_cashier_visit"]) == (3, 2)
    assert [(g["zone_id"], g["entries"], g["exits"]) for g in g900["gates"]] == [
        ("door_a", 2, 1),
        ("door_b", 2, 1),
    ]
    missing = http.get("/api/v1/runs/nope/analytics/overview")
    assert missing.status_code == 404
