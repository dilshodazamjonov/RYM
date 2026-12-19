"""Centralised exception handling with one structured error format.

Every error response has the shape

    {"error": {"code": "<machine_code>", "message": "<human text>", "details": ...}}

Messages come from application errors, which carry identifiers only. Database
driver messages, SQL, credentials and tracebacks are logged (tracebacks for
unexpected errors only) and never returned to the client.
"""

from collections.abc import Mapping
from http import HTTPStatus
from typing import Any, Final

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import InterfaceError, OperationalError, SQLAlchemyError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from starlette.exceptions import HTTPException as StarletteHTTPException

from delever_visitors.application.visitor_import import VisitorStreamConflictError
from delever_visitors.core.errors import (
    DatabaseConfigurationError,
    DatabaseUnavailableError,
    DeleverVisitorsError,
    EventConflictError,
    EventRunMismatchError,
    InvalidCursorError,
    InvalidQueryError,
    InvalidRunTransitionError,
    RunAlreadyExistsError,
    RunNotFoundError,
    RunNotWritableError,
)
from delever_visitors.core.logging_config import get_logger
from delever_visitors.domain.actions import (
    IdempotencyConflictError,
    IncidentCameraMismatchError,
    IncidentNotFoundError,
    InvalidIncidentActionError,
    ReplaySessionConflictError,
    ReplaySessionNotFoundError,
)
from delever_visitors.domain.analytics.errors import (
    AnalyticsQueryTooLargeError,
    CameraSelectionRequiredError,
)
from delever_visitors.domain.media import RunMediaConflictError

_logger = get_logger(__name__)

# Most specific first: the first matching entry wins.
_APPLICATION_ERRORS: Final[tuple[tuple[type[DeleverVisitorsError], int, str], ...]] = (
    (RunNotFoundError, 404, "run_not_found"),
    (ReplaySessionNotFoundError, 404, "replay_session_not_found"),
    (IncidentNotFoundError, 404, "incident_not_found"),
    (ReplaySessionConflictError, 409, "replay_session_conflict"),
    (InvalidIncidentActionError, 409, "invalid_incident_action"),
    (IdempotencyConflictError, 409, "idempotency_conflict"),
    (VisitorStreamConflictError, 409, "visitor_stream_conflict"),
    (RunMediaConflictError, 409, "run_media_conflict"),
    (IncidentCameraMismatchError, 422, "incident_camera_mismatch"),
    (RunAlreadyExistsError, 409, "run_already_exists"),
    (InvalidRunTransitionError, 409, "invalid_run_transition"),
    (RunNotWritableError, 409, "run_not_writable"),
    (EventConflictError, 409, "event_conflict"),
    (EventRunMismatchError, 422, "event_run_mismatch"),
    (InvalidCursorError, 422, "invalid_cursor"),
    (CameraSelectionRequiredError, 422, "camera_required"),
    (AnalyticsQueryTooLargeError, 422, "analytics_scope_too_large"),
    (InvalidQueryError, 422, "invalid_query"),
    (DatabaseConfigurationError, 503, "database_not_configured"),
    (DatabaseUnavailableError, 503, "database_unavailable"),
)

_HTTP_CODES: Final = {404: "not_found", 405: "method_not_allowed"}


def error_response(
    status_code: int,
    code: str,
    message: str,
    details: dict[str, Any] | list[dict[str, Any]] | None = None,
    headers: Mapping[str, str] | None = None,
) -> JSONResponse:
    body: dict[str, Any] = {"code": code, "message": message}
    if details is not None:
        body["details"] = details
    return JSONResponse({"error": body}, status_code=status_code, headers=headers)


def _details_for(exc: DeleverVisitorsError) -> dict[str, Any] | None:
    if isinstance(exc, EventConflictError):
        return {"scope": exc.scope, "event_ids": list(exc.event_ids)}
    if isinstance(exc, EventRunMismatchError):
        return {"event_ids": list(exc.event_ids)}
    if isinstance(exc, InvalidRunTransitionError):
        return {"current": exc.current, "requested": exc.requested}
    if isinstance(exc, RunNotWritableError):
        return {"status": exc.status}
    if isinstance(exc, InvalidIncidentActionError):
        return dict(exc.details)
    if isinstance(exc, IncidentCameraMismatchError):
        return {"cameras": list(exc.cameras)}
    if isinstance(exc, CameraSelectionRequiredError):
        return {"cameras": list(exc.cameras)}
    if isinstance(exc, AnalyticsQueryTooLargeError):
        return {"max_events": exc.limit}
    return None


async def _handle_application_error(request: Request, exc: Exception) -> JSONResponse:
    if isinstance(exc, DeleverVisitorsError):
        for error_type, status_code, code in _APPLICATION_ERRORS:
            if isinstance(exc, error_type):
                if status_code >= 500:
                    _logger.warning("%s %s -> %s", request.method, request.url.path, code)
                return error_response(status_code, code, str(exc), _details_for(exc))
    return await _handle_unexpected_error(request, exc)


async def _handle_database_error(request: Request, exc: Exception) -> JSONResponse:
    if isinstance(exc, OperationalError | InterfaceError | PoolTimeoutError):
        # Connection failures, timeouts, deadlocks and serialisation failures:
        # the request may succeed when retried.
        _logger.warning(
            "%s %s -> database unavailable (%s)",
            request.method,
            request.url.path,
            type(exc).__name__,
        )
        return error_response(
            503, "database_unavailable", "The database is temporarily unavailable"
        )
    return await _handle_unexpected_error(request, exc)


async def _handle_validation_error(request: Request, exc: Exception) -> JSONResponse:
    errors = exc.errors() if isinstance(exc, RequestValidationError) else []
    # Only location, message and type: input values and validator contexts
    # are not echoed back.
    details = [
        {
            "loc": list(error.get("loc", ())),
            "msg": str(error.get("msg", "")),
            "type": str(error.get("type", "")),
        }
        for error in errors
    ]
    return error_response(422, "validation_error", "Request validation failed", details)


async def _handle_http_error(request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, StarletteHTTPException):
        return await _handle_unexpected_error(request, exc)
    code = _HTTP_CODES.get(exc.status_code, "http_error")
    message = exc.detail if isinstance(exc.detail, str) else HTTPStatus(exc.status_code).phrase
    return error_response(exc.status_code, code, message, headers=exc.headers)


async def _handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
    _logger.error("Unhandled error on %s %s", request.method, request.url.path, exc_info=exc)
    return error_response(500, "internal_error", "Internal server error")


def install_exception_handlers(app: FastAPI) -> None:
    app.add_exception_handler(DeleverVisitorsError, _handle_application_error)
    app.add_exception_handler(SQLAlchemyError, _handle_database_error)
    app.add_exception_handler(RequestValidationError, _handle_validation_error)
    app.add_exception_handler(StarletteHTTPException, _handle_http_error)
    app.add_exception_handler(Exception, _handle_unexpected_error)
