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
from delever_vision.live_process import (
    LiveNotification,
    LiveProcessResult,
    run_live_table_process,
)
from delever_vision.reference_builder import (
    ReferenceBuildResult,
    build_reference_from_image,
    build_reference_from_video,
)
from delever_vision.state_machine import TableObservation, TableStateMachine

__all__ = [
    "AnalyticsConfig",
    "CameraConfig",
    "LiveNotification",
    "LiveProcessResult",
    "ReferenceBuildResult",
    "SeatZone",
    "ShiftAnalyticsReport",
    "StateMachineConfig",
    "TableConfig",
    "TableEvent",
    "TableObservation",
    "TableState",
    "TableStateMachine",
    "build_reference_from_image",
    "build_reference_from_video",
    "compute_multi_run_analytics",
    "compute_table_analytics",
    "render_seating_heatmap_png",
    "run_live_table_process",
    "write_analytics_report",
    "write_events_jsonl",
]
