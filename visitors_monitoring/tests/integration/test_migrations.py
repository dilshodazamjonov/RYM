"""Alembic migrations against a real PostgreSQL test database."""

from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import CheckConstraint, UniqueConstraint, inspect
from sqlalchemy.engine import Connection

from delever_visitors.core.async_runner import run_async
from delever_visitors.infrastructure.database.engine import Database
from delever_visitors.infrastructure.database.models import Base

pytestmark = pytest.mark.integration

# Every table the ORM declares (0001 runs/events plus the 0002 Stage 5B.2 tables).
TABLES = set(Base.metadata.tables)


def _inspect_schema(connection: Connection) -> dict[str, Any]:
    inspector = inspect(connection)
    tables = set(inspector.get_table_names())
    schema: dict[str, Any] = {"tables": tables}
    for table in tables & TABLES:
        schema[table] = {
            "columns": {
                column["name"]: column["nullable"] for column in inspector.get_columns(table)
            },
            "pk": inspector.get_pk_constraint(table),
            "fks": inspector.get_foreign_keys(table),
            # Unique constraints are backed by indexes; those are compared as uniques.
            "indexes": {
                index["name"]
                for index in inspector.get_indexes(table)
                if not index.get("duplicates_constraint")
            },
            "checks": {check["name"] for check in inspector.get_check_constraints(table)},
            "uniques": {u["name"] for u in inspector.get_unique_constraints(table)},
        }
    return schema


def read_schema(url: str) -> dict[str, Any]:
    async def scenario() -> dict[str, Any]:
        async with Database.create(url) as database, database.engine.connect() as connection:
            return await connection.run_sync(_inspect_schema)

    return run_async(scenario())


def test_downgrade_and_upgrade_round_trip(
    alembic_config: Config, migrated_database_url: str
) -> None:
    command.downgrade(alembic_config, "base")
    assert not read_schema(migrated_database_url)["tables"] & TABLES

    command.upgrade(alembic_config, "head")
    assert read_schema(migrated_database_url)["tables"] >= TABLES


def test_migrated_schema_matches_orm_models(migrated_database_url: str) -> None:
    schema = read_schema(migrated_database_url)

    for table in Base.metadata.tables.values():
        actual = schema[table.name]
        expected_columns = {column.name: column.nullable for column in table.columns}
        assert actual["columns"] == expected_columns
        assert set(actual["pk"]["constrained_columns"]) == {c.name for c in table.primary_key}
        assert actual["pk"]["name"] == f"pk_{table.name}"
        assert actual["indexes"] == {str(index.name) for index in table.indexes}
        expected_checks = {
            str(constraint.name)
            for constraint in table.constraints
            if isinstance(constraint, CheckConstraint)
        }
        assert actual["checks"] == expected_checks
        expected_uniques = {
            str(constraint.name)
            for constraint in table.constraints
            if isinstance(constraint, UniqueConstraint)
        }
        assert actual["uniques"] == expected_uniques


def test_events_reference_runs(migrated_database_url: str) -> None:
    fks = read_schema(migrated_database_url)["operational_events"]["fks"]

    assert len(fks) == 1
    assert fks[0]["name"] == "fk_operational_events_run_id_analysis_runs"
    assert fks[0]["referred_table"] == "analysis_runs"
    assert fks[0]["constrained_columns"] == ["run_id"]
    assert fks[0]["referred_columns"] == ["run_id"]


# --- Stage 5B.2: 0001 -> 0002 on a populated database ----------------------------------------

STAGE_5B2_TABLES = TABLES - {"analysis_runs", "operational_events"}


async def _populate_0001(url: str) -> tuple[int, int]:
    from sqlalchemy import text

    async with Database.create(url) as database, database.engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO analysis_runs (run_id, mode, status)"
                " VALUES ('m1', 'recorded', 'created')"
            )
        )
        await connection.execute(
            text(
                "INSERT INTO operational_events (run_id, event_id, schema_version, camera_id, type,"
                " source, ts_ms, table_id, attributes) VALUES ('m1', 'e1', '1.0', 'hall',"
                " 'table_state', 'table_pipeline', 2000, 'T01', '{\"state\": \"clear\"}')"
            )
        )
    return await _counts(url)


async def _counts(url: str) -> tuple[int, int]:
    from sqlalchemy import text

    async with Database.create(url) as database, database.engine.connect() as connection:
        runs = (await connection.execute(text("SELECT count(*) FROM analysis_runs"))).scalar_one()
        events = (
            await connection.execute(text("SELECT count(*) FROM operational_events"))
        ).scalar_one()
    return int(runs), int(events)


def test_upgrade_from_populated_0001_preserves_rows(
    alembic_config: Config, migrated_database_url: str
) -> None:
    url = migrated_database_url
    command.downgrade(alembic_config, "base")
    command.upgrade(alembic_config, "0001")
    assert not read_schema(url)["tables"] & STAGE_5B2_TABLES
    before = run_async(_populate_0001(url))

    command.upgrade(alembic_config, "head")
    assert read_schema(url)["tables"] >= TABLES
    assert run_async(_counts(url)) == before == (1, 1)

    command.downgrade(alembic_config, "0001")  # drops only the 5B.2 tables
    assert not read_schema(url)["tables"] & STAGE_5B2_TABLES
    assert run_async(_counts(url)) == before

    command.upgrade(alembic_config, "head")
    assert run_async(_counts(url)) == before
