"""SQL for Stage 4B analytical streams and run media (Stage 5B.2). Never commits.

Writes are `INSERT ... ON CONFLICT DO NOTHING RETURNING <key>` in chunks; rows that
were not inserted are read back and compared column by column, so an identical
re-import is a no-op and a changed record is a conflict (the caller's transaction
rolls back).
"""

from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from typing import Any, Final

from sqlalchemy import Select, Table, and_, func, literal, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from delever_visitors.domain.media import RunMedia
from delever_visitors.domain.visitor_records import (
    QueueSample,
    SpatialBin,
    VisitorRecord,
    VisitorSession,
    ZoneStay,
)
from delever_visitors.infrastructure.database.models import (
    RUN_MEDIA,
    VISITOR_QUEUE_SAMPLES,
    VISITOR_SESSIONS,
    VISITOR_SPATIAL_BINS,
    VISITOR_STREAM_IMPORTS,
    VISITOR_ZONE_STAYS,
)

CHUNK: Final = 500

STREAM_TABLES: Final[dict[str, Table]] = {
    "sessions": VISITOR_SESSIONS,
    "zone_interactions": VISITOR_ZONE_STAYS,
    "queue_samples": VISITOR_QUEUE_SAMPLES,
    "spatial_observations": VISITOR_SPATIAL_BINS,
}


def stream_row(record: VisitorRecord, seq: int) -> dict[str, Any]:
    """Column values for one validated record (no value is recomputed)."""
    base = {"run_id": record.run_id, "camera_id": record.camera_id}
    match record:
        case VisitorSession():
            return {
                **base,
                "session_id": record.session_id,
                "track_id": record.track_id,
                "first_observed_ts_ms": record.first_observed_ts_ms,
                "last_observed_ts_ms": record.last_observed_ts_ms,
                "record": record.model_dump(mode="json"),
            }
        case ZoneStay():
            return {
                **base,
                "interaction_id": record.interaction_id,
                "session_id": record.session_id,
                "zone_id": record.zone_id,
                "start_ts_ms": record.start_ts_ms,
                "end_ts_ms": record.end_ts_ms,
                "record": record.model_dump(mode="json"),
            }
        case QueueSample():
            return {
                **base,
                "zone_id": record.zone_id,
                "ts_ms": record.ts_ms,
                "seq": seq,
                "candidates": record.candidates,
                "waiting": record.waiting,
            }
        case SpatialBin():
            return {
                **base,
                "track_id": record.track_id,
                "bin_start_ts_ms": record.bin_start_ts_ms,
                "session_key": record.session_id or "",
                "bin_end_ts_ms": record.bin_end_ts_ms,
                "session_id": record.session_id,
                "x": record.x,
                "y": record.y,
                "weight_ms": record.weight_ms,
                "samples": record.samples,
                "zones": list(record.zones),
            }
    raise TypeError(f"unsupported record {type(record).__name__}")


def _chunks[T](items: Sequence[T], size: int) -> Iterator[Sequence[T]]:
    for start in range(0, len(items), size):
        yield items[start : start + size]


def _key(table: Table, row: dict[str, Any]) -> tuple[Any, ...]:
    return tuple(row[column.name] for column in table.primary_key.columns)


@dataclass(frozen=True, slots=True)
class StreamWriteResult:
    received: int
    inserted: int
    conflicting_keys: tuple[tuple[Any, ...], ...]


@dataclass(frozen=True, slots=True)
class StreamImportInfo:
    run_id: str
    camera_id: str
    stream: str
    record_count: int
    content_sha256: str
    source_name: str
    provenance: dict[str, Any]


class VisitorStreamRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # --- Writes ---------------------------------------------------------------------

    async def write_rows(self, stream: str, rows: Sequence[dict[str, Any]]) -> StreamWriteResult:
        table = STREAM_TABLES[stream]
        pk = list(table.primary_key.columns)
        inserted: set[tuple[Any, ...]] = set()
        for chunk in _chunks(rows, CHUNK):
            statement = (
                pg_insert(table)
                .values(list(chunk))
                .on_conflict_do_nothing(index_elements=[c.name for c in pk])
                .returning(*pk)
            )
            result = await self._session.execute(statement)
            inserted.update(tuple(row) for row in result.all())
        skipped = [row for row in rows if _key(table, row) not in inserted]
        conflicts: list[tuple[Any, ...]] = []
        for chunk in _chunks(skipped, CHUNK):
            by_key = {_key(table, row): row for row in chunk}
            condition = or_(
                *(and_(*(c == v for c, v in zip(pk, key, strict=True))) for key in by_key)
            )
            result = await self._session.execute(select(*table.c).where(condition))
            for stored in result.mappings():
                stored_row = dict(stored)
                key = _key(table, stored_row)
                if stored_row != by_key[key]:
                    conflicts.append(key)
        return StreamWriteResult(len(rows), len(inserted), tuple(conflicts))

    async def get_import(self, run_id: str, camera_id: str, stream: str) -> StreamImportInfo | None:
        table = VISITOR_STREAM_IMPORTS
        result = await self._session.execute(
            select(*table.c).where(
                table.c.run_id == run_id, table.c.camera_id == camera_id, table.c.stream == stream
            )
        )
        row = result.mappings().one_or_none()
        if row is None:
            return None
        return StreamImportInfo(
            run_id=row["run_id"],
            camera_id=row["camera_id"],
            stream=row["stream"],
            record_count=int(row["record_count"]),
            content_sha256=row["content_sha256"],
            source_name=row["source_name"],
            provenance=dict(row["provenance"]),
        )

    async def add_import(self, info: StreamImportInfo) -> None:
        await self._session.execute(
            pg_insert(VISITOR_STREAM_IMPORTS).values(
                run_id=info.run_id,
                camera_id=info.camera_id,
                stream=info.stream,
                record_count=info.record_count,
                content_sha256=info.content_sha256,
                source_name=info.source_name,
                provenance=info.provenance,
            )
        )

    async def get_media(self, run_id: str, camera_id: str) -> RunMedia | None:
        rows = await self.list_media(run_id, camera_id=camera_id)
        return rows[0] if rows else None

    async def list_media(self, run_id: str, *, camera_id: str | None = None) -> list[RunMedia]:
        table = RUN_MEDIA
        statement = select(*table.c).where(table.c.run_id == run_id)
        if camera_id is not None:
            statement = statement.where(table.c.camera_id == camera_id)
        result = await self._session.execute(statement.order_by(table.c.camera_id))
        return [
            RunMedia.model_validate(
                {k: v for k, v in dict(row).items() if k not in {"run_id", "created_at"}}
            )
            for row in result.mappings()
        ]

    async def add_media(self, run_id: str, media: RunMedia) -> None:
        await self._session.execute(
            pg_insert(RUN_MEDIA).values(run_id=run_id, **media.model_dump(mode="json"))
        )

    # --- Reads for analytics ----------------------------------------------------------

    async def imports(self, run_id: str, camera_id: str) -> dict[str, StreamImportInfo]:
        table = VISITOR_STREAM_IMPORTS
        result = await self._session.execute(
            select(*table.c).where(table.c.run_id == run_id, table.c.camera_id == camera_id)
        )
        return {
            row["stream"]: StreamImportInfo(
                run_id=row["run_id"],
                camera_id=row["camera_id"],
                stream=row["stream"],
                record_count=int(row["record_count"]),
                content_sha256=row["content_sha256"],
                source_name=row["source_name"],
                provenance=dict(row["provenance"]),
            )
            for row in result.mappings()
        }

    async def sessions_started(
        self, run_id: str, camera_id: str, as_of_ms: int
    ) -> list[VisitorSession]:
        table = VISITOR_SESSIONS
        result = await self._session.execute(
            select(table.c.record)
            .where(
                table.c.run_id == run_id,
                table.c.camera_id == camera_id,
                table.c.first_observed_ts_ms <= as_of_ms,
            )
            .order_by(table.c.first_observed_ts_ms, table.c.session_id)
        )
        return [VisitorSession.model_validate(row) for row in result.scalars()]

    async def zone_stays_started(
        self, run_id: str, camera_id: str, as_of_ms: int
    ) -> list[ZoneStay]:
        table = VISITOR_ZONE_STAYS
        result = await self._session.execute(
            select(table.c.record)
            .where(
                table.c.run_id == run_id,
                table.c.camera_id == camera_id,
                table.c.start_ts_ms <= as_of_ms,
            )
            .order_by(table.c.start_ts_ms, table.c.interaction_id)
        )
        return [ZoneStay.model_validate(row) for row in result.scalars()]

    async def queue_samples(
        self, run_id: str, camera_id: str, as_of_ms: int
    ) -> list[tuple[str, int, int, int, int]]:
        """(zone_id, ts_ms, seq, candidates, waiting) with ts_ms <= as_of_ms, ordered."""
        table = VISITOR_QUEUE_SAMPLES
        result = await self._session.execute(
            select(table.c.zone_id, table.c.ts_ms, table.c.seq, table.c.candidates, table.c.waiting)
            .where(
                table.c.run_id == run_id,
                table.c.camera_id == camera_id,
                table.c.ts_ms <= as_of_ms,
            )
            .order_by(table.c.zone_id, table.c.ts_ms, table.c.seq)
        )
        return [(str(z), int(t), int(s), int(c), int(w)) for z, t, s, c, w in result.all()]

    async def heatmap_cells(
        self,
        run_id: str,
        camera_id: str,
        *,
        from_ms: int,
        to_ms: int,
        grid_w: int,
        grid_h: int,
    ) -> tuple[list[tuple[int, int, int, int]], int, int]:
        """Aggregate in SQL: [(col, row, weight_ms, bins)], total weight, bin count."""
        statement = build_heatmap_select(
            run_id, camera_id, from_ms=from_ms, to_ms=to_ms, grid_w=grid_w, grid_h=grid_h
        )
        result = await self._session.execute(statement)
        cells: list[tuple[int, int, int, int]] = []
        for raw in result.all():
            values: tuple[Any, ...] = tuple(raw)
            cells.append((int(values[0]), int(values[1]), int(values[2]), int(values[3])))
        return cells, sum(c[2] for c in cells), sum(c[3] for c in cells)


def build_heatmap_select(
    run_id: str, camera_id: str, *, from_ms: int, to_ms: int, grid_w: int, grid_h: int
) -> Select[Any]:
    """Weight per grid cell of bins fully inside [from_ms, to_ms].

    A cell index is floor(coordinate * size), clamped to size - 1 so that x = 1.0
    or y = 1.0 (the right/bottom edge) falls in the last cell.
    """
    table = VISITOR_SPATIAL_BINS
    col = func.least(func.floor(table.c.x * literal(grid_w)), literal(grid_w - 1)).label("col")
    row = func.least(func.floor(table.c.y * literal(grid_h)), literal(grid_h - 1)).label("row")
    columns: list[Any] = [col, row, func.sum(table.c.weight_ms), func.count()]
    return (
        select(*columns)
        .where(
            table.c.run_id == run_id,
            table.c.camera_id == camera_id,
            table.c.bin_start_ts_ms >= from_ms,
            table.c.bin_end_ts_ms <= to_ms,
        )
        .group_by(col, row)
        .order_by(row, col)
    )


def build_zone_located_select(
    run_id: str, camera_id: str, *, from_ms: int, to_ms: int
) -> Select[Any]:
    """Located person-time per producer zone tag of bins fully inside [from_ms, to_ms].

    A bin tagged with several zones counts in each of them (Stage 7: compared with zone
    stays to show how much of a zone's dwell has a reliable floor position).
    """
    table = VISITOR_SPATIAL_BINS
    zone = func.jsonb_array_elements_text(table.c.zones).label("zone")
    inner = (
        select(zone, table.c.weight_ms.label("weight_ms"))
        .where(
            table.c.run_id == run_id,
            table.c.camera_id == camera_id,
            table.c.bin_start_ts_ms >= from_ms,
            table.c.bin_end_ts_ms <= to_ms,
        )
        .subquery("tagged")
    )
    columns: list[Any] = [inner.c.zone, func.sum(inner.c.weight_ms)]
    return select(*columns).group_by(inner.c.zone).order_by(inner.c.zone)


async def zone_located_ms(
    session: AsyncSession, run_id: str, camera_id: str, *, from_ms: int, to_ms: int
) -> dict[str, int]:
    result = await session.execute(
        build_zone_located_select(run_id, camera_id, from_ms=from_ms, to_ms=to_ms)
    )
    out: dict[str, int] = {}
    for raw in result.all():
        values: tuple[Any, ...] = tuple(raw)
        out[str(values[0])] = int(values[1])
    return out


async def stream_cameras(session: AsyncSession, run_id: str) -> list[str]:
    table = VISITOR_STREAM_IMPORTS
    result = await session.execute(
        select(table.c.camera_id)
        .where(table.c.run_id == run_id)
        .distinct()
        .order_by(table.c.camera_id)
    )
    return [str(value) for value in result.scalars()]


async def spatial_totals(
    session: AsyncSession, run_id: str, camera_id: str, *, from_ms: int, to_ms: int
) -> tuple[int, int]:
    """Independent sum of eligible bin weights and bin count (heatmap mass check)."""
    table = VISITOR_SPATIAL_BINS
    columns: list[Any] = [func.coalesce(func.sum(table.c.weight_ms), 0), func.count()]
    result = await session.execute(
        select(*columns).where(
            table.c.run_id == run_id,
            table.c.camera_id == camera_id,
            table.c.bin_start_ts_ms >= from_ms,
            table.c.bin_end_ts_ms <= to_ms,
        )
    )
    row: tuple[Any, ...] = tuple(result.one())
    return int(row[0]), int(row[1])
