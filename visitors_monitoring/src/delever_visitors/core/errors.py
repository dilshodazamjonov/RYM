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
