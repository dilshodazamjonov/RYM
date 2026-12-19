"""Replay sessions, incident actions, run media and Stage 4B visitor streams.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-19 16:00:00+00:00

Additive only: no existing table, column, constraint or index changes, so the
Stage 5B.1 routes keep working on a database at 0001 and existing rows are
untouched by the upgrade. Mirrors the Stage 5B.2 part of
`delever_visitors.infrastructure.database.models`.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002"
down_revision: str | Sequence[str] | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ID = 256


def _run_id(primary_key: bool = False) -> sa.Column:  # type: ignore[type-arg]
    return sa.Column(
        "run_id", sa.String(length=_ID, collation="C"), nullable=False, primary_key=primary_key
    )


def _now(name: str) -> sa.Column:  # type: ignore[type-arg]
    return sa.Column(
        name, sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )


def _jsonb(name: str) -> sa.Column:  # type: ignore[type-arg]
    return sa.Column(name, postgresql.JSONB(astext_type=sa.Text()), nullable=False)


def upgrade() -> None:
    op.create_table(
        "replay_sessions",
        sa.Column("session_id", sa.String(length=64, collation="C"), nullable=False),
        _run_id(),
        sa.Column("label", sa.String(length=200), nullable=True),
        _now("created_at"),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["analysis_runs.run_id"],
            name=op.f("fk_replay_sessions_run_id_analysis_runs"),
        ),
        sa.PrimaryKeyConstraint("session_id", name=op.f("pk_replay_sessions")),
    )
    op.create_index(
        op.f("ix_replay_sessions_run_id_created_at"),
        "replay_sessions",
        ["run_id", "created_at"],
    )

    op.create_table(
        "incident_actions",
        sa.Column("action_id", sa.String(length=64, collation="C"), nullable=False),
        sa.Column("session_id", sa.String(length=64, collation="C"), nullable=False),
        _run_id(),
        sa.Column("camera_id", sa.String(length=_ID), nullable=False),
        sa.Column("incident_id", sa.String(length=_ID), nullable=False),
        sa.Column("table_id", sa.String(length=_ID), nullable=False),
        sa.Column("action_type", sa.String(length=32), nullable=False),
        sa.Column("actor_id", sa.String(length=128), nullable=False),
        sa.Column("actor_verified", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("recording_ts_ms", sa.BigInteger(), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("request_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("note", sa.String(length=500), nullable=True),
        _now("created_at"),
        sa.CheckConstraint(
            "action_type IN ('acknowledge', 'still_in_use')",
            name=op.f("ck_incident_actions_action_type_valid"),
        ),
        sa.CheckConstraint(
            "recording_ts_ms >= 0", name=op.f("ck_incident_actions_recording_ts_ms_non_negative")
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["analysis_runs.run_id"],
            name=op.f("fk_incident_actions_run_id_analysis_runs"),
        ),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["replay_sessions.session_id"],
            name=op.f("fk_incident_actions_session_id_replay_sessions"),
        ),
        sa.PrimaryKeyConstraint("action_id", name=op.f("pk_incident_actions")),
        sa.UniqueConstraint(
            "session_id", "idempotency_key", name=op.f("uq_incident_actions_idempotency")
        ),
        sa.UniqueConstraint(
            "session_id",
            "camera_id",
            "incident_id",
            "action_type",
            name=op.f("uq_incident_actions_once"),
        ),
    )
    op.create_index(
        op.f("ix_incident_actions_session_incident_ts"),
        "incident_actions",
        ["session_id", "camera_id", "incident_id", "recording_ts_ms"],
    )

    op.create_table(
        "run_media",
        _run_id(),
        sa.Column("camera_id", sa.String(length=_ID), nullable=False),
        sa.Column("media_id", sa.String(length=_ID), nullable=False),
        sa.Column("duration_ms", sa.BigInteger(), nullable=True),
        sa.Column("duration_verified", sa.Boolean(), nullable=False),
        sa.Column("offset_ms", sa.BigInteger(), nullable=False),
        sa.Column("coverage_start_ms", sa.BigInteger(), nullable=True),
        sa.Column("coverage_end_ms", sa.BigInteger(), nullable=True),
        sa.Column("frame_count", sa.BigInteger(), nullable=True),
        sa.Column("nominal_fps", sa.Double(), nullable=True),
        _jsonb("source"),
        _now("created_at"),
        sa.CheckConstraint("duration_ms >= 0", name=op.f("ck_run_media_duration_ms_non_negative")),
        sa.CheckConstraint(
            "coverage_start_ms >= 0 AND coverage_end_ms >= coverage_start_ms",
            name=op.f("ck_run_media_coverage_valid"),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(source) = 'object'", name=op.f("ck_run_media_source_is_object")
        ),
        sa.ForeignKeyConstraint(
            ["run_id"], ["analysis_runs.run_id"], name=op.f("fk_run_media_run_id_analysis_runs")
        ),
        sa.PrimaryKeyConstraint("run_id", "camera_id", name=op.f("pk_run_media")),
    )

    op.create_table(
        "visitor_stream_imports",
        _run_id(),
        sa.Column("camera_id", sa.String(length=_ID), nullable=False),
        sa.Column("stream", sa.String(length=32), nullable=False),
        sa.Column("record_count", sa.BigInteger(), nullable=False),
        sa.Column("content_sha256", sa.String(length=64), nullable=False),
        sa.Column("source_name", sa.String(length=_ID), nullable=False),
        _jsonb("provenance"),
        _now("imported_at"),
        sa.CheckConstraint(
            "stream IN ('sessions', 'zone_interactions', 'queue_samples', 'spatial_observations')",
            name=op.f("ck_visitor_stream_imports_stream_valid"),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(provenance) = 'object'",
            name=op.f("ck_visitor_stream_imports_provenance_is_object"),
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["analysis_runs.run_id"],
            name=op.f("fk_visitor_stream_imports_run_id_analysis_runs"),
        ),
        sa.PrimaryKeyConstraint(
            "run_id", "camera_id", "stream", name=op.f("pk_visitor_stream_imports")
        ),
    )

    op.create_table(
        "visitor_sessions",
        _run_id(),
        sa.Column("camera_id", sa.String(length=_ID), nullable=False),
        sa.Column("session_id", sa.String(length=_ID), nullable=False),
        sa.Column("track_id", sa.String(length=_ID), nullable=False),
        sa.Column("first_observed_ts_ms", sa.BigInteger(), nullable=False),
        sa.Column("last_observed_ts_ms", sa.BigInteger(), nullable=False),
        _jsonb("record"),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["analysis_runs.run_id"],
            name=op.f("fk_visitor_sessions_run_id_analysis_runs"),
        ),
        sa.PrimaryKeyConstraint(
            "run_id", "camera_id", "session_id", name=op.f("pk_visitor_sessions")
        ),
    )
    op.create_index(
        op.f("ix_visitor_sessions_run_id_camera_id_first_observed_ts_ms"),
        "visitor_sessions",
        ["run_id", "camera_id", "first_observed_ts_ms"],
    )

    op.create_table(
        "visitor_zone_stays",
        _run_id(),
        sa.Column("camera_id", sa.String(length=_ID), nullable=False),
        sa.Column("interaction_id", sa.String(length=_ID), nullable=False),
        sa.Column("session_id", sa.String(length=_ID), nullable=False),
        sa.Column("zone_id", sa.String(length=_ID), nullable=False),
        sa.Column("start_ts_ms", sa.BigInteger(), nullable=False),
        sa.Column("end_ts_ms", sa.BigInteger(), nullable=False),
        _jsonb("record"),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["analysis_runs.run_id"],
            name=op.f("fk_visitor_zone_stays_run_id_analysis_runs"),
        ),
        sa.PrimaryKeyConstraint(
            "run_id", "camera_id", "interaction_id", name=op.f("pk_visitor_zone_stays")
        ),
    )
    op.create_index(
        op.f("ix_visitor_zone_stays_run_id_camera_id_start_ts_ms"),
        "visitor_zone_stays",
        ["run_id", "camera_id", "start_ts_ms"],
    )

    op.create_table(
        "visitor_queue_samples",
        _run_id(),
        sa.Column("camera_id", sa.String(length=_ID), nullable=False),
        sa.Column("zone_id", sa.String(length=_ID), nullable=False),
        sa.Column("ts_ms", sa.BigInteger(), nullable=False),
        sa.Column("seq", sa.BigInteger(), nullable=False),
        sa.Column("candidates", sa.BigInteger(), nullable=False),
        sa.Column("waiting", sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["analysis_runs.run_id"],
            name=op.f("fk_visitor_queue_samples_run_id_analysis_runs"),
        ),
        sa.PrimaryKeyConstraint(
            "run_id",
            "camera_id",
            "zone_id",
            "ts_ms",
            "seq",
            name=op.f("pk_visitor_queue_samples"),
        ),
    )

    op.create_table(
        "visitor_spatial_bins",
        _run_id(),
        sa.Column("camera_id", sa.String(length=_ID), nullable=False),
        sa.Column("track_id", sa.String(length=_ID), nullable=False),
        sa.Column("bin_start_ts_ms", sa.BigInteger(), nullable=False),
        sa.Column("session_key", sa.String(length=_ID), nullable=False),
        sa.Column("bin_end_ts_ms", sa.BigInteger(), nullable=False),
        sa.Column("session_id", sa.String(length=_ID), nullable=True),
        sa.Column("x", sa.Double(), nullable=False),
        sa.Column("y", sa.Double(), nullable=False),
        sa.Column("weight_ms", sa.BigInteger(), nullable=False),
        sa.Column("samples", sa.BigInteger(), nullable=False),
        _jsonb("zones"),
        sa.CheckConstraint(
            "x >= 0 AND x <= 1 AND y >= 0 AND y <= 1",
            name=op.f("ck_visitor_spatial_bins_position_normalized"),
        ),
        sa.CheckConstraint(
            "weight_ms >= 0 AND bin_end_ts_ms > bin_start_ts_ms",
            name=op.f("ck_visitor_spatial_bins_bin_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["analysis_runs.run_id"],
            name=op.f("fk_visitor_spatial_bins_run_id_analysis_runs"),
        ),
        sa.PrimaryKeyConstraint(
            "run_id",
            "camera_id",
            "track_id",
            "bin_start_ts_ms",
            "session_key",
            name=op.f("pk_visitor_spatial_bins"),
        ),
    )
    op.create_index(
        op.f("ix_visitor_spatial_bins_run_id_camera_id_bin_start_ts_ms"),
        "visitor_spatial_bins",
        ["run_id", "camera_id", "bin_start_ts_ms"],
    )


def downgrade() -> None:
    # Destroys only Stage 5B.2 data; analysis_runs and operational_events stay.
    op.drop_table("visitor_spatial_bins")
    op.drop_table("visitor_queue_samples")
    op.drop_table("visitor_zone_stays")
    op.drop_table("visitor_sessions")
    op.drop_table("visitor_stream_imports")
    op.drop_table("run_media")
    op.drop_table("incident_actions")
    op.drop_table("replay_sessions")
