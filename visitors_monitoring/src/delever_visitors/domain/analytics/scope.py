"""Camera scope of an analytics request (which cameras exist, which one is selected)."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from delever_visitors.domain.analytics.errors import CameraSelectionRequiredError
from delever_visitors.domain.analytics.inventory import CameraInventory


@dataclass(frozen=True, slots=True)
class CameraEventSummary:
    """Stored events of one camera in one run (all timestamps, not limited by as_of)."""

    camera_id: str
    event_count: int
    first_ts_ms: int
    latest_ts_ms: int


def available_cameras(
    summaries: Iterable[CameraEventSummary], inventories: Mapping[str, CameraInventory]
) -> list[str]:
    return sorted({summary.camera_id for summary in summaries} | set(inventories))


def latest_event_in_scope(
    summaries: Iterable[CameraEventSummary], camera_id: str | None
) -> int | None:
    """Latest stored ts_ms of the selected camera (or of the whole run)."""
    latest = [
        summary.latest_ts_ms
        for summary in summaries
        if camera_id is None or summary.camera_id == camera_id
    ]
    return max(latest) if latest else None


def require_single_camera(
    run_id: str, cameras: list[str], camera_id: str | None, what: str
) -> None:
    """Refuse to merge several independent cameras into one series."""
    if camera_id is None and len(cameras) > 1:
        raise CameraSelectionRequiredError(run_id, tuple(cameras), what)
