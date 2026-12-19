"""SQLAlchemy declarative schema (ORM records, not domain models).

The classes define the tables for Alembic and type-checked column access.
Repositories issue Core statements against the `Table` objects exported at the
bottom (`ANALYSIS_RUNS`, `OPERATIONAL_EVENTS`) and convert rows into domain
models, so no ORM instance ever leaves the infrastructure layer.

Keep this module and `migrations/versions/` in step: every column, constraint
and index here must exist with the same name in a migration.

Design notes
------------
* Identifiers are `VARCHAR(256) COLLATE "C"` where they take part in ordering
  (`run_id`, `event_id`): byte order is locale-independent, so pagination and
  tie-breaking behave identically on every PostgreSQL installation.
* `ts_ms` and `duration_ms` are BIGINT milliseconds on the run timeline.
* `operational_events` stores each event once: common fields as columns,
  the remaining type-specific fields in `attributes` (JSONB). No full payload
  copy is kept, so the two representations cannot disagree.
* `ingested_at`, `created_at` and `updated_at` are database bookkeeping times
  and never replace run-timeline timestamps.
* Status and mode are VARCHAR + CHECK instead of PostgreSQL enums: adding a
  value later is a plain constraint migration.
"""

from datetime import datetime
from typing import Any, Final

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Double,
    ForeignKey,
    Index,
    MetaData,
    String,
    Table,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

IDENTIFIER_LENGTH: Final = 256

NAMING_CONVENTION: Final = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


def _ordered_identifier() -> String:
    """Identifier type with byte-order collation (used for keyset ordering)."""
    return String(IDENTIFIER_LENGTH, collation="C")


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class AnalysisRunRecord(Base):
    __tablename__ = "analysis_runs"
    __table_args__ = (
        CheckConstraint("mode IN ('recorded', 'live')", name="mode_valid"),
        CheckConstraint(
            "status IN ('created', 'running', 'completed', 'failed', 'cancelled')",
            name="status_valid",
        ),
        CheckConstraint("duration_ms >= 0", name="duration_ms_non_negative"),
        CheckConstraint("jsonb_typeof(metadata) = 'object'", name="metadata_is_object"),
        # Newest-first run listing with a (created_at, run_id) keyset.
        Index("ix_analysis_runs_created_at_run_id", "created_at", "run_id"),
    )

    run_id: Mapped[str] = mapped_column(_ordered_identifier(), primary_key=True)
    mode: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16))
    started_at_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    duration_ms: Mapped[int | None] = mapped_column(BigInteger)
    # Column "metadata"; the attribute is renamed because DeclarativeBase
    # reserves `metadata`.
    run_metadata: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSONB, server_default=text("'{}'::jsonb")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # Set explicitly to now() by every UPDATE the repositories issue.
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class OperationalEventRecord(Base):
    __tablename__ = "operational_events"
    __table_args__ = (
        CheckConstraint("ts_ms >= 0", name="ts_ms_non_negative"),
        CheckConstraint("confidence >= 0 AND confidence <= 1", name="confidence_range"),
        CheckConstraint("jsonb_typeof(attributes) = 'object'", name="attributes_is_object"),
        # Chronological replay and timestamp ranges within a run (keyset order).
        Index("ix_operational_events_run_ts", "run_id", "ts_ms", "event_id"),
        # Per-camera timelines.
        Index("ix_operational_events_run_camera_ts", "run_id", "camera_id", "ts_ms", "event_id"),
        # Event-type filtering (e.g. only cleaning events).
        Index("ix_operational_events_run_type_ts", "run_id", "type", "ts_ms", "event_id"),
        # Visitor track, table and incident lookups; partial because most
        # events carry only one of these identifiers.
        Index(
            "ix_operational_events_run_track_ts",
            "run_id",
            "track_id",
            "ts_ms",
            "event_id",
            postgresql_where=text("track_id IS NOT NULL"),
        ),
        Index(
            "ix_operational_events_run_table_ts",
            "run_id",
            "table_id",
            "ts_ms",
            "event_id",
            postgresql_where=text("table_id IS NOT NULL"),
        ),
        Index(
            "ix_operational_events_run_incident_ts",
            "run_id",
            "incident_id",
            "ts_ms",
            "event_id",
            postgresql_where=text("incident_id IS NOT NULL"),
        ),
    )

    # Primary key (run_id, event_id) is the deduplication key.
    run_id: Mapped[str] = mapped_column(
        _ordered_identifier(), ForeignKey("analysis_runs.run_id"), primary_key=True
    )
    event_id: Mapped[str] = mapped_column(_ordered_identifier(), primary_key=True)
    schema_version: Mapped[str] = mapped_column(String(16))
    camera_id: Mapped[str] = mapped_column(String(IDENTIFIER_LENGTH))
    type: Mapped[str] = mapped_column(String(64))
    source: Mapped[str] = mapped_column(String(32))
    ts_ms: Mapped[int] = mapped_column(BigInteger)
    confidence: Mapped[float | None] = mapped_column(Double)
    track_id: Mapped[str | None] = mapped_column(String(IDENTIFIER_LENGTH))
    table_id: Mapped[str | None] = mapped_column(String(IDENTIFIER_LENGTH))
    incident_id: Mapped[str | None] = mapped_column(String(IDENTIFIER_LENGTH))
    attributes: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    ingested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


ANALYSIS_RUNS: Final[Table] = Base.metadata.tables[AnalysisRunRecord.__tablename__]
OPERATIONAL_EVENTS: Final[Table] = Base.metadata.tables[OperationalEventRecord.__tablename__]


# --- Stage 5B.2: replay sessions, staff actions, media, visitor analytics ---------------
#
# Additive tables only (migration 0002). Nothing above reads them, so a database at
# revision 0001 keeps serving the Stage 5B.1 routes unchanged.

INCIDENT_ACTION_TYPES: Final = ("acknowledge", "still_in_use")
VISITOR_STREAMS: Final = ("sessions", "zone_interactions", "queue_samples", "spatial_observations")


def _run_fk() -> ForeignKey:
    return ForeignKey("analysis_runs.run_id")


class ReplaySessionRecord(Base):
    """A shared demo replay: staff actions belong to one session, never to the run."""

    __tablename__ = "replay_sessions"
    __table_args__ = (Index("ix_replay_sessions_run_id_created_at", "run_id", "created_at"),)

    session_id: Mapped[str] = mapped_column(String(64, collation="C"), primary_key=True)
    run_id: Mapped[str] = mapped_column(_ordered_identifier(), _run_fk())
    label: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class IncidentActionRecord(Base):
    """One staff action on a cleaning incident inside a replay session (audit row)."""

    __tablename__ = "incident_actions"
    __table_args__ = (
        CheckConstraint(
            "action_type IN ('acknowledge', 'still_in_use', 'staff_completed')",
            name="action_type_valid",
        ),
        CheckConstraint("recording_ts_ms >= 0", name="recording_ts_ms_non_negative"),
        # Stage 7: a completion stores the camera grace period in force; nothing else does.
        CheckConstraint(
            "(action_type = 'staff_completed') = (verification_grace_ms IS NOT NULL) "
            "AND (verification_grace_ms IS NULL OR verification_grace_ms >= 0)",
            name="verification_grace_ms_valid",
        ),
        # A retried request (same key) finds its earlier result.
        UniqueConstraint("session_id", "idempotency_key", name="uq_incident_actions_idempotency"),
        # At most one claim, one review request and one completion per incident and session.
        UniqueConstraint(
            "session_id", "camera_id", "incident_id", "action_type", name="uq_incident_actions_once"
        ),
        Index(
            "ix_incident_actions_session_incident_ts",
            "session_id",
            "camera_id",
            "incident_id",
            "recording_ts_ms",
        ),
    )

    action_id: Mapped[str] = mapped_column(String(64, collation="C"), primary_key=True)
    session_id: Mapped[str] = mapped_column(
        String(64, collation="C"), ForeignKey("replay_sessions.session_id")
    )
    run_id: Mapped[str] = mapped_column(_ordered_identifier(), _run_fk())
    camera_id: Mapped[str] = mapped_column(String(IDENTIFIER_LENGTH))
    incident_id: Mapped[str] = mapped_column(String(IDENTIFIER_LENGTH))
    table_id: Mapped[str] = mapped_column(String(IDENTIFIER_LENGTH))
    action_type: Mapped[str] = mapped_column(String(32))
    actor_id: Mapped[str] = mapped_column(String(128))
    actor_verified: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    recording_ts_ms: Mapped[int] = mapped_column(BigInteger)
    idempotency_key: Mapped[str] = mapped_column(String(128))
    request_fingerprint: Mapped[str] = mapped_column(String(64))
    note: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    verification_grace_ms: Mapped[int | None] = mapped_column(BigInteger)


class RunMediaRecord(Base):
    """Verified recording timing of one camera in a run (no file paths are stored)."""

    __tablename__ = "run_media"
    __table_args__ = (
        CheckConstraint("duration_ms >= 0", name="duration_ms_non_negative"),
        CheckConstraint(
            "coverage_start_ms >= 0 AND coverage_end_ms >= coverage_start_ms",
            name="coverage_valid",
        ),
        CheckConstraint("jsonb_typeof(source) = 'object'", name="source_is_object"),
    )

    run_id: Mapped[str] = mapped_column(_ordered_identifier(), _run_fk(), primary_key=True)
    camera_id: Mapped[str] = mapped_column(String(IDENTIFIER_LENGTH), primary_key=True)
    media_id: Mapped[str] = mapped_column(String(IDENTIFIER_LENGTH))
    duration_ms: Mapped[int | None] = mapped_column(BigInteger)
    duration_verified: Mapped[bool] = mapped_column(Boolean)
    offset_ms: Mapped[int] = mapped_column(BigInteger)
    coverage_start_ms: Mapped[int | None] = mapped_column(BigInteger)
    coverage_end_ms: Mapped[int | None] = mapped_column(BigInteger)
    frame_count: Mapped[int | None] = mapped_column(BigInteger)
    nominal_fps: Mapped[float | None] = mapped_column(Double)
    source: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class VisitorStreamImportRecord(Base):
    """Which Stage 4B analytical streams a run/camera holds, with provenance."""

    __tablename__ = "visitor_stream_imports"
    __table_args__ = (
        CheckConstraint(
            "stream IN ('sessions', 'zone_interactions', 'queue_samples', 'spatial_observations')",
            name="stream_valid",
        ),
        CheckConstraint("jsonb_typeof(provenance) = 'object'", name="provenance_is_object"),
    )

    run_id: Mapped[str] = mapped_column(_ordered_identifier(), _run_fk(), primary_key=True)
    camera_id: Mapped[str] = mapped_column(String(IDENTIFIER_LENGTH), primary_key=True)
    stream: Mapped[str] = mapped_column(String(32), primary_key=True)
    record_count: Mapped[int] = mapped_column(BigInteger)
    content_sha256: Mapped[str] = mapped_column(String(64))
    source_name: Mapped[str] = mapped_column(String(IDENTIFIER_LENGTH))
    provenance: Mapped[dict[str, Any]] = mapped_column(JSONB)
    imported_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class VisitorSessionRecord(Base):
    __tablename__ = "visitor_sessions"
    __table_args__ = (
        Index(
            "ix_visitor_sessions_run_id_camera_id_first_observed_ts_ms",
            "run_id",
            "camera_id",
            "first_observed_ts_ms",
        ),
    )

    run_id: Mapped[str] = mapped_column(_ordered_identifier(), _run_fk(), primary_key=True)
    camera_id: Mapped[str] = mapped_column(String(IDENTIFIER_LENGTH), primary_key=True)
    session_id: Mapped[str] = mapped_column(String(IDENTIFIER_LENGTH), primary_key=True)
    track_id: Mapped[str] = mapped_column(String(IDENTIFIER_LENGTH))
    first_observed_ts_ms: Mapped[int] = mapped_column(BigInteger)
    last_observed_ts_ms: Mapped[int] = mapped_column(BigInteger)
    record: Mapped[dict[str, Any]] = mapped_column(JSONB)


class VisitorZoneStayRecord(Base):
    __tablename__ = "visitor_zone_stays"
    __table_args__ = (
        Index(
            "ix_visitor_zone_stays_run_id_camera_id_start_ts_ms",
            "run_id",
            "camera_id",
            "start_ts_ms",
        ),
    )

    run_id: Mapped[str] = mapped_column(_ordered_identifier(), _run_fk(), primary_key=True)
    camera_id: Mapped[str] = mapped_column(String(IDENTIFIER_LENGTH), primary_key=True)
    interaction_id: Mapped[str] = mapped_column(String(IDENTIFIER_LENGTH), primary_key=True)
    session_id: Mapped[str] = mapped_column(String(IDENTIFIER_LENGTH))
    zone_id: Mapped[str] = mapped_column(String(IDENTIFIER_LENGTH))
    start_ts_ms: Mapped[int] = mapped_column(BigInteger)
    end_ts_ms: Mapped[int] = mapped_column(BigInteger)
    record: Mapped[dict[str, Any]] = mapped_column(JSONB)


class VisitorQueueSampleRecord(Base):
    __tablename__ = "visitor_queue_samples"

    run_id: Mapped[str] = mapped_column(_ordered_identifier(), _run_fk(), primary_key=True)
    camera_id: Mapped[str] = mapped_column(String(IDENTIFIER_LENGTH), primary_key=True)
    zone_id: Mapped[str] = mapped_column(String(IDENTIFIER_LENGTH), primary_key=True)
    ts_ms: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    # Occurrence index among samples of one zone at the same ts_ms, in file order
    # (Stage 4B writes a second, forced sample at the final timestamp after closing
    # every session at recording end; both are kept).
    seq: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    candidates: Mapped[int] = mapped_column(BigInteger)
    waiting: Mapped[int] = mapped_column(BigInteger)


class VisitorSpatialBinRecord(Base):
    __tablename__ = "visitor_spatial_bins"
    __table_args__ = (
        CheckConstraint("x >= 0 AND x <= 1 AND y >= 0 AND y <= 1", name="position_normalized"),
        CheckConstraint("weight_ms >= 0 AND bin_end_ts_ms > bin_start_ts_ms", name="bin_valid"),
        Index(
            "ix_visitor_spatial_bins_run_id_camera_id_bin_start_ts_ms",
            "run_id",
            "camera_id",
            "bin_start_ts_ms",
        ),
    )

    run_id: Mapped[str] = mapped_column(_ordered_identifier(), _run_fk(), primary_key=True)
    camera_id: Mapped[str] = mapped_column(String(IDENTIFIER_LENGTH), primary_key=True)
    track_id: Mapped[str] = mapped_column(String(IDENTIFIER_LENGTH), primary_key=True)
    bin_start_ts_ms: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    # session_id or "" (the producer splits a bin when the track's session changes).
    session_key: Mapped[str] = mapped_column(String(IDENTIFIER_LENGTH), primary_key=True)
    bin_end_ts_ms: Mapped[int] = mapped_column(BigInteger)
    session_id: Mapped[str | None] = mapped_column(String(IDENTIFIER_LENGTH))
    x: Mapped[float] = mapped_column(Double)
    y: Mapped[float] = mapped_column(Double)
    weight_ms: Mapped[int] = mapped_column(BigInteger)
    samples: Mapped[int] = mapped_column(BigInteger)
    zones: Mapped[list[str]] = mapped_column(JSONB)


REPLAY_SESSIONS: Final[Table] = Base.metadata.tables["replay_sessions"]
INCIDENT_ACTIONS: Final[Table] = Base.metadata.tables["incident_actions"]
RUN_MEDIA: Final[Table] = Base.metadata.tables["run_media"]
VISITOR_STREAM_IMPORTS: Final[Table] = Base.metadata.tables["visitor_stream_imports"]
VISITOR_SESSIONS: Final[Table] = Base.metadata.tables["visitor_sessions"]
VISITOR_ZONE_STAYS: Final[Table] = Base.metadata.tables["visitor_zone_stays"]
VISITOR_QUEUE_SAMPLES: Final[Table] = Base.metadata.tables["visitor_queue_samples"]
VISITOR_SPATIAL_BINS: Final[Table] = Base.metadata.tables["visitor_spatial_bins"]
