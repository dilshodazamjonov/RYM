"""HTTP routers. Handlers only translate HTTP to service calls and back."""

from typing import Annotated, Any, Final

from fastapi import Path as PathParam

from delever_visitors.api.schemas import ErrorResponse

ERROR_RESPONSES: Final[dict[int | str, dict[str, Any]]] = {
    404: {"model": ErrorResponse, "description": "Unknown run"},
    409: {"model": ErrorResponse, "description": "Conflict"},
    422: {"model": ErrorResponse, "description": "Invalid request"},
    500: {"model": ErrorResponse, "description": "Unexpected error"},
    503: {"model": ErrorResponse, "description": "Database not configured or unavailable"},
}

RunIdPath = Annotated[
    str, PathParam(min_length=1, max_length=256, pattern=r"^\S+$", examples=["demo1"])
]
