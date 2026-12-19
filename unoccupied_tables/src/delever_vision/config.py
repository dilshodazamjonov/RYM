"""Camera configuration models for fixed-camera dining room monitoring.

Coordinates are normalized in [0.0, 1.0] relative to frame width and height so
configs remain valid across resized streams and snapshots.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, field_validator


Point2D = tuple[float, float]


def _validate_polygon(points: list[Point2D], label: str) -> list[Point2D]:
    if len(points) < 3:
        raise ValueError(f"{label} must contain at least 3 vertices")
    for x, y in points:
        if not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0):
            raise ValueError(
                f"{label} vertex ({x}, {y}) must use normalized coordinates in [0.0, 1.0]"
            )
    return points


class SeatZone(BaseModel):
    """Polygonal region around a table where seated guests appear."""

    seat_id: str = Field(..., description="Stable seat zone identifier, e.g. T01_S1")
    polygon: list[Point2D] = Field(
        ..., description="Normalized [x, y] vertices (0..1) outlining the seat zone"
    )

    @field_validator("polygon")
    @classmethod
    def check_polygon(cls, value: list[Point2D]) -> list[Point2D]:
        return _validate_polygon(value, "seat_zone.polygon")


class TableConfig(BaseModel):
    """Fixed table definition with tabletop outline, seat zones, and capacity."""

    table_id: str = Field(..., description="Stable table identifier, e.g. T01")
    zone: str = Field(..., description="Floor zone label, e.g. window, center, patio")
    seat_count: int = Field(..., ge=1, le=20, description="Number of seats at this table")
    table_outline: list[Point2D] = Field(
        ..., description="Normalized [x, y] polygon outlining the tabletop surface"
    )
    seat_zones: list[SeatZone] = Field(
        default_factory=list,
        description="Polygons covering the seating area(s) around the tabletop",
    )
    excluded: bool = Field(
        default=False,
        description="Exclude table from live alerts (e.g. reserved, closed, obstructed)",
    )
    monitor_dirty: bool = Field(
        default=True,
        description="Enable dirty/cleaning detection for this table (set false for occupancy-only or condiment bars)",
    )
    notes: str = Field(default="", description="Optional operator note")

    @field_validator("table_outline")
    @classmethod
    def check_outline(cls, value: list[Point2D]) -> list[Point2D]:
        return _validate_polygon(value, "table_outline")


class StateMachineConfig(BaseModel):
    """Hysteresis, minimum-duration, and occlusion/dropout thresholds (in ms)."""

    # Entering / leaving occupied (tuned to resist passing & lingering waiters/browsers)
    occupied_enter_ms: int = Field(
        default=12000,
        ge=500,
        description="Minimum sustained seated presence to enter occupied (filters passing & pausing waiters)",
    )
    absence_grace_ms: int = Field(
        default=25000,
        ge=1000,
        description="Grace period before ending occupied (prevents short absences from splitting visits)",
    )
    reoccupy_dirty_confirm_ms: int = Field(
        default=20000,
        ge=1000,
        description="Sustained seated presence to flag reoccupation of a dirty table (lets waiters clear/wipe safely)",
    )

    # Dirty detection control & false-positive suppression
    enable_dirty_detection: bool = Field(
        default=True,
        description="Master switch to enable/disable dirty status and cleaning alerts for this table",
    )
    min_dirty_confidence: float = Field(
        default=0.55,
        ge=0.0,
        le=1.0,
        description="Minimum observation confidence required to enter dirty state",
    )
    dirty_confirm_ms: int = Field(
        default=4000,
        ge=500,
        description="Sustained visible items required to confirm dirty state",
    )
    clear_to_dirty_confirm_ms: int = Field(
        default=10000,
        ge=500,
        description="Stricter sustained duration required for CLEAR -> DIRTY without a prior seated guest",
    )
    clear_to_dirty_min_confidence: float = Field(
        default=0.70,
        ge=0.0,
        le=1.0,
        description="Higher confidence required for CLEAR -> DIRTY without a prior seated guest",
    )
    post_clear_cooldown_ms: int = Field(
        default=15000,
        ge=0,
        description="Cooldown after DIRTY -> CLEAR before CLEAR -> DIRTY can re-trigger on flicker",
    )
    clear_confirm_ms: int = Field(
        default=6000,
        ge=500,
        description="Sustained visibly clear surface required to confirm clear and resolve incidents",
    )
    cleaning_alert_delay_ms: int = Field(
        default=60000,
        ge=1000,
        description="Observed dirty duration (from departure) before opening cleaning_opened",
    )

    # Hysteresis window (k-of-n smoothing for raw frame votes)
    vote_window_size: int = Field(
        default=5, ge=1, le=30, description="Sliding window length for raw signal smoothing"
    )
    items_enter_votes: int = Field(
        default=4, ge=1, description="Minimum votes in window to assert items_present=True"
    )
    items_exit_votes: int = Field(
        default=1, ge=0, description="Maximum votes in window to assert items_present=False"
    )
    seated_enter_votes: int = Field(
        default=4, ge=1, description="Minimum votes in window to assert seated_present=True"
    )
    seated_exit_votes: int = Field(
        default=1, ge=0, description="Maximum votes in window to assert seated_present=False"
    )

    # Occlusion, low confidence, and camera dropout -> unknown
    min_confidence_enter_unknown: float = Field(
        default=0.35, ge=0.0, le=1.0, description="Confidence below this enters unknown"
    )
    min_confidence_exit_unknown: float = Field(
        default=0.45, ge=0.0, le=1.0, description="Confidence at or above this can exit unknown"
    )
    max_occlusion_enter_unknown: float = Field(
        default=0.55, ge=0.0, le=1.0, description="Occlusion at or above this enters unknown"
    )
    max_occlusion_exit_unknown: float = Field(
        default=0.40, ge=0.0, le=1.0, description="Occlusion at or below this can exit unknown"
    )
    unknown_enter_ms: int = Field(
        default=2000,
        ge=0,
        description="Sustained occlusion/low confidence before emitting unknown (dropouts enter immediately)",
    )
    unknown_exit_ms: int = Field(
        default=2000,
        ge=0,
        description="Sustained clear visibility required before leaving unknown",
    )
    max_frame_gap_ms: int = Field(
        default=3000,
        ge=500,
        description="Timestamp gap exceeding this is treated as a camera dropout",
    )


class Resolution(BaseModel):
    width: int = Field(..., gt=0)
    height: int = Field(..., gt=0)


class CameraConfig(BaseModel):
    """Per-clip / per-camera spatial configuration shared with Dilshod."""

    schema_version: Literal["1.0"] = "1.0"
    camera_id: str = Field(..., description="Stable camera identifier, e.g. hall")
    clip_id: str = Field(..., description="Identifier of the source clip or stream")
    video_path: str = Field(
        default="",
        description="Workspace-relative path to the clip (if running on recorded footage)",
    )
    split: Literal["dev", "eval", "demo"] = Field(
        default="dev",
        description="Dataset role: dev (tuning/prototyping), eval (reserved evaluation only), or demo",
    )
    resolution: Resolution
    fps_hint: float = Field(default=30.0, gt=0.0)
    sample_fps: float = Field(
        default=2.0, gt=0.0, description="Target sampling rate for CV inference"
    )
    tables: list[TableConfig] = Field(..., min_length=1)
    thresholds: StateMachineConfig = Field(default_factory=StateMachineConfig)

    @field_validator("tables")
    @classmethod
    def check_unique_table_ids(cls, tables: list[TableConfig]) -> list[TableConfig]:
        seen: set[str] = set()
        for t in tables:
            if t.table_id in seen:
                raise ValueError(f"Duplicate table_id: {t.table_id}")
            seen.add(t.table_id)
        return tables

    @classmethod
    def from_json_file(cls, path: str | Path) -> CameraConfig:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls.model_validate(data)

    def to_json_file(self, path: str | Path) -> None:
        out = Path(path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(self.model_dump_json(indent=2) + "\n", encoding="utf-8")


def export_camera_config_schema(path: str | Path) -> None:
    """Write the JSON Schema for CameraConfig so Dilshod can validate configs."""
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    schema = CameraConfig.model_json_schema()
    out.write_text(json.dumps(schema, indent=2) + "\n", encoding="utf-8")
