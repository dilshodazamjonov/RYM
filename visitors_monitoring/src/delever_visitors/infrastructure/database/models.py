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
    CheckConstraint,
    DateTime,
    Double,
    ForeignKey,
    Index,
    MetaData,
    String,
    Table,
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
