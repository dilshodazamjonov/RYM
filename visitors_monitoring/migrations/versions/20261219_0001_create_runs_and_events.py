"""Create analysis_runs and operational_events.

Revision ID: 0001
Revises:
Create Date: 2026-12-19 00:00:00+00:00

Mirrors `delever_visitors.infrastructure.database.models`. Constraint and
index names are spelled out with `op.f()` so they match the ORM naming
convention exactly.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# Revision identifiers, used by Alembic.
revision: str = "0001"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "analysis_runs",
        sa.Column("run_id", sa.String(length=256, collation="C"), nullable=False),
        sa.Column("mode", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("started_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("duration_ms", sa.BigInteger(), nullable=True),
        sa.Column(
            "metadata",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "mode IN ('recorded', 'live')",
            name=op.f("ck_analysis_runs_mode_valid"),
        ),
        sa.CheckConstraint(
            "status IN ('created', 'running', 'completed', 'failed', 'cancelled')",
            name=op.f("ck_analysis_runs_status_valid"),
        ),
        sa.CheckConstraint(
            "duration_ms >= 0",
            name=op.f("ck_analysis_runs_duration_ms_non_negative"),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(metadata) = 'object'",
            name=op.f("ck_analysis_runs_metadata_is_object"),
        ),
        sa.PrimaryKeyConstraint("run_id", name=op.f("pk_analysis_runs")),
    )
    op.create_index(
        "ix_analysis_runs_created_at_run_id",
        "analysis_runs",
        ["created_at", "run_id"],
        unique=False,
    )

    op.create_table(
        "operational_events",
        sa.Column("run_id", sa.String(length=256, collation="C"), nullable=False),
        sa.Column("event_id", sa.String(length=256, collation="C"), nullable=False),
        sa.Column("schema_version", sa.String(length=16), nullable=False),
        sa.Column("camera_id", sa.String(length=256), nullable=False),
        sa.Column("type", sa.String(length=64), nullable=False),
        sa.Column("source", sa.String(length=32), nullable=False),
        sa.Column("ts_ms", sa.BigInteger(), nullable=False),
        sa.Column("confidence", sa.Double(), nullable=True),
        sa.Column("track_id", sa.String(length=256), nullable=True),
        sa.Column("table_id", sa.String(length=256), nullable=True),
        sa.Column("incident_id", sa.String(length=256), nullable=True),
        sa.Column(
            "attributes",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "ingested_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "ts_ms >= 0",
            name=op.f("ck_operational_events_ts_ms_non_negative"),
        ),
        sa.CheckConstraint(
            "confidence >= 0 AND confidence <= 1",
            name=op.f("ck_operational_events_confidence_range"),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(attributes) = 'object'",
            name=op.f("ck_operational_events_attributes_is_object"),
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["analysis_runs.run_id"],
            name=op.f("fk_operational_events_run_id_analysis_runs"),
        ),
        sa.PrimaryKeyConstraint("run_id", "event_id", name=op.f("pk_operational_events")),
    )
    op.create_index(
        "ix_operational_events_run_ts",
        "operational_events",
        ["run_id", "ts_ms", "event_id"],
        unique=False,
    )
    op.create_index(
        "ix_operational_events_run_camera_ts",
        "operational_events",
        ["run_id", "camera_id", "ts_ms", "event_id"],
        unique=False,
    )
    op.create_index(
        "ix_operational_events_run_type_ts",
        "operational_events",
        ["run_id", "type", "ts_ms", "event_id"],
        unique=False,
    )
    op.create_index(
        "ix_operational_events_run_track_ts",
        "operational_events",
        ["run_id", "track_id", "ts_ms", "event_id"],
        unique=False,
        postgresql_where=sa.text("track_id IS NOT NULL"),
    )
    op.create_index(
        "ix_operational_events_run_table_ts",
        "operational_events",
        ["run_id", "table_id", "ts_ms", "event_id"],
        unique=False,
        postgresql_where=sa.text("table_id IS NOT NULL"),
    )
    op.create_index(
        "ix_operational_events_run_incident_ts",
        "operational_events",
        ["run_id", "incident_id", "ts_ms", "event_id"],
        unique=False,
        postgresql_where=sa.text("incident_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_operational_events_run_incident_ts", table_name="operational_events")
    op.drop_index("ix_operational_events_run_table_ts", table_name="operational_events")
    op.drop_index("ix_operational_events_run_track_ts", table_name="operational_events")
    op.drop_index("ix_operational_events_run_type_ts", table_name="operational_events")
    op.drop_index("ix_operational_events_run_camera_ts", table_name="operational_events")
    op.drop_index("ix_operational_events_run_ts", table_name="operational_events")
    op.drop_table("operational_events")
    op.drop_index("ix_analysis_runs_created_at_run_id", table_name="analysis_runs")
    op.drop_table("analysis_runs")
