"""Errors of the visitor-event stage.

Defined here rather than in `core.errors` because `core/` is read-only during
the parallel Stage 4A/4B work; see docs/visitor_events.md (integration notes).
"""

from delever_visitors.core.errors import DeleverVisitorsError


class VisitorEventsError(DeleverVisitorsError):
    """Base class for visitor-event failures."""


class CameraConfigError(VisitorEventsError, ValueError):
    """A visitor-event camera configuration file is missing or invalid."""


class VisitorEventsInputError(VisitorEventsError, ValueError):
    """Tracking input is malformed, partial, inconsistent or belongs to another camera."""


class VisitorEventsOutputExistsError(VisitorEventsError):
    """Outputs of this run and camera already exist; nothing is overwritten by default."""
