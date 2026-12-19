"""Application-specific exceptions.

Only exceptions with a concrete caller today are defined here. Pydantic's
`ValidationError` remains the error for invalid settings and contract models.
"""


class DeleverVisitorsError(Exception):
    """Base class for errors raised deliberately by this application."""


class ProjectRootNotFoundError(DeleverVisitorsError):
    """The project root could not be derived and was not configured explicitly."""


class UnrecognizedModelLabelError(DeleverVisitorsError, ValueError):
    """A detector produced a class label with no defined normalised meaning.

    Raised instead of guessing, so an unexpected class is never treated as a
    clean table.
    """

    def __init__(self, label: str, known_labels: tuple[str, ...]) -> None:
        self.label = label
        self.known_labels = known_labels
        known = ", ".join(known_labels)
        super().__init__(f"Unrecognized table model label {label!r}; expected one of: {known}")


class ExternalEventFormatError(DeleverVisitorsError, ValueError):
    """A record from an external event producer violates its contract."""

    def __init__(self, source_name: str, line_number: int, detail: str) -> None:
        self.source_name = source_name
        self.line_number = line_number
        self.detail = detail
        super().__init__(f"{source_name}:{line_number}: {detail}")


# --- Persistence and backend (Stage 2) -------------------------------------------
#
# Messages carry identifiers only (run_id, event_id, status names). They never
# include database URLs, credentials, SQL or event payloads, because API
# responses may show them.

_MAX_IDS_IN_MESSAGE = 10


def _format_ids(ids: tuple[str, ...]) -> str:
    shown = ", ".join(ids[:_MAX_IDS_IN_MESSAGE])
    hidden = len(ids) - _MAX_IDS_IN_MESSAGE
    return f"{shown} (+{hidden} more)" if hidden > 0 else shown


class DatabaseConfigurationError(DeleverVisitorsError):
    """Database settings are missing or unusable. Never contains the URL itself."""


class DatabaseUnavailableError(DeleverVisitorsError):
    """The database could not be reached in time."""


class RunNotFoundError(DeleverVisitorsError, LookupError):
    """The referenced analysis run does not exist."""

    def __init__(self, run_id: str) -> None:
        self.run_id = run_id
        super().__init__(f"Analysis run {run_id!r} does not exist")


class RunAlreadyExistsError(DeleverVisitorsError):
    """An analysis run with this run_id is already registered."""

    def __init__(self, run_id: str) -> None:
        self.run_id = run_id
        super().__init__(f"Analysis run {run_id!r} already exists")


class InvalidRunTransitionError(DeleverVisitorsError):
    """A lifecycle update is not allowed from the run's current status."""

    def __init__(self, run_id: str, current: str, requested: str | None, reason: str) -> None:
        self.run_id = run_id
        self.current = current
        self.requested = requested
        super().__init__(f"Analysis run {run_id!r}: {reason}")


class RunNotWritableError(DeleverVisitorsError):
    """Events can no longer be added to a run in a terminal status."""

    def __init__(self, run_id: str, status: str) -> None:
        self.run_id = run_id
        self.status = status
        super().__init__(f"Analysis run {run_id!r} is {status}; it no longer accepts events")


class EventRunMismatchError(DeleverVisitorsError, ValueError):
    """Some events in a batch belong to a different run than the target run."""

    def __init__(self, run_id: str, event_ids: tuple[str, ...]) -> None:
        self.run_id = run_id
        self.event_ids = event_ids
        super().__init__(
            f"{len(event_ids)} event(s) do not belong to run {run_id!r}: {_format_ids(event_ids)}"
        )


class EventConflictError(DeleverVisitorsError):
    """An event_id was reused with different content; the whole batch is rejected.

    `scope` is "batch" when two events inside the incoming batch disagree and
    "stored" when an incoming event disagrees with the persisted one.
    """

    def __init__(self, run_id: str, event_ids: tuple[str, ...], *, scope: str) -> None:
        self.run_id = run_id
        self.event_ids = event_ids
        self.scope = scope
        where = "within the batch" if scope == "batch" else "with stored events"
        super().__init__(
            f"{len(event_ids)} event_id(s) in run {run_id!r} conflict {where} "
            f"(same event_id, different content): {_format_ids(event_ids)}"
        )


class InvalidQueryError(DeleverVisitorsError, ValueError):
    """Query filters or pagination parameters are invalid."""


class InvalidCursorError(InvalidQueryError):
    """A pagination cursor is malformed, tampered with or of the wrong kind."""


# --- Video processing and inference (Stage 3) -------------------------------------
#
# Messages name files by path and live sources by their redacted label only;
# RTSP credentials never appear.


class OptionalDependencyError(DeleverVisitorsError):
    """A vision library (OpenCV, PyTorch, Ultralytics) is not installed."""


class VideoSourceError(DeleverVisitorsError):
    """Base class for video acquisition failures."""


class VideoSourceNotFoundError(VideoSourceError):
    """A recorded video file does not exist or is not a regular file."""


class VideoOpenError(VideoSourceError):
    """The decoder could not open the source (unsupported format, codec or device)."""


class VideoDecodeError(VideoSourceError):
    """Frames could not be decoded from an opened source."""


class LiveSourceUnavailableError(VideoSourceError):
    """A live camera stayed unreachable after the bounded reconnection attempts."""


class TimestampError(DeleverVisitorsError):
    """A frame timestamp cannot be established without guessing a frame rate."""


class ModelWeightsError(DeleverVisitorsError):
    """Model weights are missing, remote, unsupported or lack the required class."""


class InferenceDeviceError(DeleverVisitorsError):
    """The explicitly requested inference device is not available."""


class DetectionError(DeleverVisitorsError):
    """The detector failed while running inference on a frame."""


class OutputExistsError(DeleverVisitorsError):
    """Output for this run and camera already exists (or is being written)."""


# --- Tracking (Stage 4A) -------------------------------------------------------------


class TrackingInputError(DeleverVisitorsError):
    """Observation input for tracking is missing, malformed or inconsistent.

    Examples: a JSONL line that is not a frame record, records of several
    cameras in one file, or timestamps that do not increase.
    """


class TrackingError(DeleverVisitorsError):
    """The tracker broke an invariant (for example it reissued a track identifier)."""
