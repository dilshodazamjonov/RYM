"""Query errors raised by the analytics layer (HTTP 422 through the API handlers)."""

from delever_visitors.core.errors import InvalidQueryError


class CameraSelectionRequiredError(InvalidQueryError):
    """The request would merge independent cameras; the caller must pick one."""

    def __init__(self, run_id: str, cameras: tuple[str, ...], what: str) -> None:
        self.run_id = run_id
        self.cameras = cameras
        super().__init__(
            f"Run {run_id!r} has {len(cameras)} cameras; pass camera_id to request {what} "
            "(independent cameras are never combined)"
        )


class AnalyticsQueryTooLargeError(InvalidQueryError):
    """The selected events exceed the bounded in-memory projection size."""

    def __init__(self, run_id: str, limit: int) -> None:
        self.run_id = run_id
        self.limit = limit
        super().__init__(
            f"Run {run_id!r} has more than {limit} events in the requested scope; "
            "narrow it with camera_id or as_of_ms"
        )
