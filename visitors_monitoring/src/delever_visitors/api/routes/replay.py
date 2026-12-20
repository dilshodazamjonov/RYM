"""Replay sessions and staff actions on cleaning incidents (Stage 5B.2, feature switch).

Registered only when `enable_stage_5b2` is set. Actions belong to a replay session
shared by the participating clients; ordinary analytics never include them. GET
requests never write.
"""

from typing import Annotated

from fastapi import APIRouter, Path, Query, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field

from delever_visitors.api.dependencies import ReplayServiceDep, get_settings
from delever_visitors.api.routes import ERROR_RESPONSES, RunIdPath
from delever_visitors.domain.actions import (
    ActionRequest,
    ActionResult,
    IncidentStaffState,
    ReplaySession,
    SessionId,
)
from delever_visitors.domain.analytics.models import IncidentStatus
from delever_visitors.domain.analytics.session_board import SessionIncidents
from delever_visitors.domain.primitives import Identifier

router = APIRouter(
    prefix="/api/v1/runs/{run_id}", tags=["replay sessions"], responses=ERROR_RESPONSES
)

SessionPath = Annotated[str, Path(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.:-]+$")]
IncidentPath = Annotated[str, Path(min_length=1, max_length=256, pattern=r"^\S+$")]
CameraQuery = Annotated[str | None, Query(min_length=1, max_length=256, pattern=r"^\S+$")]
AsOfQuery = Annotated[int | None, Query(ge=0, description="Replay instant (playhead, ms).")]


class SessionCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: SessionId | None = Field(
        default=None,
        description="Reuse to reload a session on another client; omit for a fresh one.",
    )
    label: Annotated[str, Field(min_length=1, max_length=200)] | None = None


class CleaningWorkflowSettings(BaseModel):
    camera_verification_enabled: bool = Field(
        description="False (Stage 8B.1 MVP, default): an employee's 'Mark as cleaned' closes the "
        "task. True: the camera must confirm a completion (Stage 7/8B)."
    )
    verification_grace_ms: int = Field(
        description="Grace period after a completion when camera verification is on."
    )


@router.get(
    "/cleaning-workflow",
    response_model=CleaningWorkflowSettings,
    summary="How staff completions are treated (deployment setting, the same for every run)",
)
async def cleaning_workflow(run_id: RunIdPath, request: Request) -> CleaningWorkflowSettings:
    """Read-only; needs no database. Lets a client without a shared session follow the API."""
    settings = get_settings(request)
    return CleaningWorkflowSettings(
        camera_verification_enabled=settings.enable_camera_verification,
        verification_grace_ms=settings.cleaning_verification_grace_ms,
    )


class SessionResponse(BaseModel):
    session: ReplaySession
    created: bool
    action_count: int


@router.post(
    "/replay-sessions",
    status_code=status.HTTP_201_CREATED,
    response_model=SessionResponse,
    responses={200: {"model": SessionResponse, "description": "Existing session reloaded"}},
)
async def open_session(
    run_id: RunIdPath, body: SessionCreateRequest, service: ReplayServiceDep, response: Response
) -> SessionResponse:
    """Start a fresh replay session (201) or reload an existing one by id (200)."""
    session, created = await service.open_session(
        run_id, session_id=body.session_id, label=body.label
    )
    count = 0
    if not created:
        response.status_code = status.HTTP_200_OK
        _, count = await service.get_session(run_id, session.session_id)
    return SessionResponse(session=session, created=created, action_count=count)


@router.get("/replay-sessions/{session_id}", response_model=SessionResponse)
async def get_session(
    run_id: RunIdPath, session_id: SessionPath, service: ReplayServiceDep
) -> SessionResponse:
    session, count = await service.get_session(run_id, session_id)
    return SessionResponse(session=session, created=False, action_count=count)


@router.get("/replay-sessions/{session_id}/incidents", response_model=SessionIncidents)
async def session_incidents(
    run_id: RunIdPath,
    session_id: SessionPath,
    service: ReplayServiceDep,
    camera_id: CameraQuery = None,
    as_of_ms: AsOfQuery = None,
    incident_status: Annotated[
        list[IncidentStatus] | None, Query(alias="status", description="open, review, resolved")
    ] = None,
) -> SessionIncidents:
    """Staff board at `as_of_ms`: every incident with this session's visible actions."""
    return await service.session_incidents(
        run_id, session_id, camera_id=camera_id, as_of_ms=as_of_ms, statuses=incident_status or ()
    )


@router.post(
    "/incidents/{incident_id}/actions",
    status_code=status.HTTP_201_CREATED,
    response_model=ActionResult,
    responses={200: {"model": ActionResult, "description": "Idempotent retry: earlier result"}},
)
async def add_action(
    run_id: RunIdPath,
    incident_id: IncidentPath,
    body: ActionRequest,
    service: ReplayServiceDep,
    response: Response,
) -> ActionResult:
    """Record `acknowledge` ("I'll take it"), `still_in_use` ("Still in use") or
    `staff_completed` ("Mark as cleaned", Stage 7: the claiming actor only).

    No action resolves the incident or marks a table clean on the camera's behalf: a
    completion closes the employee's assignment, and camera verification stays separate.
    201 for a new action, 200 for a retry with the same `idempotency_key` and payload.
    """
    result, created = await service.apply_action(run_id, incident_id, body)
    if not created:
        response.status_code = status.HTTP_200_OK
    return result


@router.get("/incidents/{incident_id}/actions", response_model=IncidentStaffState)
async def incident_actions(
    run_id: RunIdPath,
    incident_id: IncidentPath,
    service: ReplayServiceDep,
    session_id: Annotated[str, Query(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.:-]+$")],
    camera_id: Annotated[Identifier, Query(min_length=1, max_length=256, pattern=r"^\S+$")],
    as_of_ms: Annotated[int, Query(ge=0, description="Replay instant (playhead, ms).")],
) -> IncidentStaffState:
    """The incident's state and visible action history in one replay session."""
    return await service.incident_state(
        run_id, incident_id, session_id=session_id, camera_id=camera_id, as_of_ms=as_of_ms
    )
