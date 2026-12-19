"""The initial Alembic migration against a real PostgreSQL test database."""

from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import CheckConstraint, inspect
from sqlalchemy.engine import Connection

from delever_visitors.core.async_runner import run_async
from delever_visitors.infrastructure.database.engine import Database
from delever_visitors.infrastructure.database.models import Base

pytestmark = pytest.mark.integration

TABLES = {"analysis_runs", "operational_events"}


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
            "indexes": {index["name"] for index in inspector.get_indexes(table)},
            "checks": {check["name"] for check in inspector.get_check_constraints(table)},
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


def test_events_reference_runs(migrated_database_url: str) -> None:
    fks = read_schema(migrated_database_url)["operational_events"]["fks"]

    assert len(fks) == 1
    assert fks[0]["name"] == "fk_operational_events_run_id_analysis_runs"
    assert fks[0]["referred_table"] == "analysis_runs"
    assert fks[0]["constrained_columns"] == ["run_id"]
    assert fks[0]["referred_columns"] == ["run_id"]
