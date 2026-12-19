"""Delever Vision — Table monitoring, state machine, analytics, and CV evaluation."""

from delever_vision.analytics import (
    AnalyticsConfig,
    ShiftAnalyticsReport,
    compute_multi_run_analytics,
    compute_table_analytics,
    render_seating_heatmap_png,
    write_analytics_report,
)
from delever_vision.config import CameraConfig, SeatZone, StateMachineConfig, TableConfig
from delever_vision.events import TableEvent, TableState, write_events_jsonl
from delever_vision.state_machine import TableObservation, TableStateMachine

__all__ = [
    "AnalyticsConfig",
    "CameraConfig",
    "SeatZone",
    "ShiftAnalyticsReport",
    "StateMachineConfig",
    "TableConfig",
    "TableEvent",
    "TableObservation",
    "TableState",
    "TableStateMachine",
    "compute_table_analytics",
    "render_seating_heatmap_png",
    "write_analytics_report",
    "write_events_jsonl",
]
