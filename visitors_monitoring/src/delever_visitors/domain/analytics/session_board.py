"""Staff board: the replay-time incident projection plus one session's staff actions.

The incident list is exactly the Stage 5B.1 projection at `as_of_ms`; the session
adds who took responsibility, who asked for a review and who marked the table
cleaned, using actions with `recording_ts_ms <= as_of_ms`. Camera verification of a
completion is derived from the camera's own events (Stage 7, see
`domain.cleaning_workflow`). Producer events are never modified.
"""

from collections.abc import Mapping, Sequence

from pydantic import BaseModel, ConfigDict, Field

from delever_visitors.domain.actions import (
    ACTOR_NOTE,
    IncidentAction,
    StaffAssignment,
    StaffReview,
    StaffStatus,
    completion_of,
    staff_status_of,
)
from delever_visitors.domain.analytics.models import (
    CleaningIncident,
    CleaningPerformance,
    IncidentsAnalytics,
    Timeline,
)
from delever_visitors.domain.analytics.projection import duration_stats
from delever_visitors.domain.cleaning_workflow import (
    CameraVerification,
    CleaningWorkflowSummary,
    CompletionCounts,
    StaffCompletion,
    verification_state,
)
from delever_visitors.domain.tables import TableState


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class BoardIncident(_Model):
    incident: CleaningIncident
    staff_status: StaffStatus
    assignment: StaffAssignment | None
    assignment_active: bool = Field(
        description="Claimed and not yet closed by a staff completion or camera resolution."
    )
    staff_review: StaffReview | None
    completion: StaffCompletion | None
    verification: CameraVerification
    visible_actions: int
    hidden_later_actions: int


class ActiveAssignment(_Model):
    actor_id: str
    incident_id: str
    camera_id: str
    table_id: str
    since_ms: int


class SessionIncidents(_Model):
    session_id: str
    run_id: str
    camera_id: str | None
    timeline: Timeline
    performance: CleaningPerformance = Field(
        description="Camera-event performance (staff actions never change it)."
    )
    incidents: list[BoardIncident]
    active_assignments: list[ActiveAssignment] = Field(
        description="Open assignments per employee at as_of_ms (a completion closes one)."
    )
    workflow: CleaningWorkflowSummary = Field(
        description="Manager summary over every incident in scope (ignores the status filter)."
    )
    actor_note: str = ACTOR_NOTE


TableStates = Mapping[tuple[str, str], TableState | None]


def _board_row(
    incident: CleaningIncident,
    actions: Sequence[IncidentAction],
    camera_state: TableState | None,
    as_of: int,
) -> BoardIncident:
    mine = sorted(
        (
            a
            for a in actions
            if (a.camera_id, a.incident_id) == (incident.camera_id, incident.incident_id)
        ),
        key=lambda a: (a.recording_ts_ms, a.created_at, a.action_id),
    )
    visible = [a for a in mine if a.recording_ts_ms <= as_of]
    claim = next((a for a in visible if a.action_type == "acknowledge"), None)
    review = next((a for a in visible if a.action_type == "still_in_use"), None)
    completion = completion_of(
        next((a for a in visible if a.action_type == "staff_completed"), None)
    )
    resolved = incident.status == "resolved"
    verification = verification_state(
        completion, incident.resolved_at_ms if resolved else None, camera_state, as_of
    )
    # Every projected incident is listed (as in 5B.1, even one whose opening is missing).
    status = staff_status_of(
        opened=True,
        resolved=resolved,
        review=review is not None or incident.status == "review",
        claimed=claim is not None,
        verification=verification,
    )
    return BoardIncident(
        incident=incident,
        staff_status=status,
        assignment=(
            StaffAssignment(
                action_id=claim.action_id,
                actor_id=claim.actor_id,
                actor_verified=claim.actor_verified,
                acknowledged_at_ms=claim.recording_ts_ms,
            )
            if claim
            else None
        ),
        assignment_active=claim is not None and completion is None and not resolved,
        staff_review=(
            StaffReview(
                action_id=review.action_id,
                actor_id=review.actor_id,
                actor_verified=review.actor_verified,
                requested_at_ms=review.recording_ts_ms,
            )
            if review
            else None
        ),
        completion=completion,
        verification=verification,
        visible_actions=len(visible),
        hidden_later_actions=len(mine) - len(visible),
    )


def workflow_summary(
    rows: Sequence[BoardIncident], as_of: int, grace_ms: int
) -> CleaningWorkflowSummary:
    """Manager metrics from board rows at `as_of` (only measured intervals)."""
    opened = [r for r in rows if r.incident.opened_at_ms is not None]
    alert_to_claim: list[int] = []
    to_completion: list[int] = []
    to_verification: list[int] = []
    alert_to_ready: list[int] = []
    dirty_to_ready: list[int] = []
    for r in opened:
        inc = r.incident
        opened_at = inc.opened_at_ms
        assert opened_at is not None
        if r.assignment is not None:
            alert_to_claim.append(r.assignment.acknowledged_at_ms - opened_at)
            if r.completion is not None:
                to_completion.append(r.completion.completed_at_ms - r.assignment.acknowledged_at_ms)
        if r.verification.completion_to_verification_ms is not None:
            to_verification.append(r.verification.completion_to_verification_ms)
        if inc.status == "resolved" and inc.resolved_at_ms is not None:
            alert_to_ready.append(inc.resolved_at_ms - opened_at)
            if inc.dirty_to_resolution_ms is not None and inc.dirty_start_observed:
                dirty_to_ready.append(inc.dirty_to_resolution_ms)
    status = [r.staff_status for r in opened]
    vstat = [r.verification.status for r in opened]
    return CleaningWorkflowSummary(
        as_of_ms=as_of,
        verification_grace_ms=grace_ms,
        alerts_opened=len(opened),
        outstanding=sum(s in ("open_unassigned", "assigned", "review_requested") for s in status),
        unassigned=status.count("open_unassigned"),
        assigned=status.count("assigned"),
        awaiting_verification=vstat.count("pending"),
        requiring_review=status.count("verification_review") + status.count("review_requested"),
        verification_unavailable=vstat.count("unavailable"),
        completions=CompletionCounts(
            staff_completed=sum(r.completion is not None for r in opened),
            camera_verified_after_staff=vstat.count("verified"),
            staff_only_unverified=sum(
                v in ("pending", "review_required", "unavailable") for v in vstat
            ),
            camera_only=vstat.count("camera_only"),
        ),
        alert_to_claim=duration_stats(alert_to_claim),
        assignment_to_completion=duration_stats(to_completion),
        completion_to_verification=duration_stats(to_verification),
        alert_to_ready=duration_stats(alert_to_ready),
        dirty_to_ready=duration_stats(dirty_to_ready),
    )


def session_board(
    session_id: str,
    incidents: IncidentsAnalytics,
    actions: Sequence[IncidentAction],
    *,
    table_states: TableStates | None = None,
    all_incidents: Sequence[CleaningIncident] | None = None,
    verification_grace_ms: int = 0,
) -> SessionIncidents:
    """Board rows for `incidents` (possibly status-filtered).

    `all_incidents` (default: the same list) feeds the workflow summary and the active
    assignments, so a status filter never changes the manager figures. `table_states`
    maps `(camera_id, table_id)` to the camera's latest state at as_of (None = never
    observed); a missing entry means the camera cannot verify that table.
    """
    as_of = incidents.timeline.as_of_ms
    states = table_states or {}

    def row(incident: CleaningIncident) -> BoardIncident:
        state = states.get((incident.camera_id, incident.table_id))
        return _board_row(incident, actions, state, as_of)

    rows = [row(i) for i in incidents.incidents]
    every = rows if all_incidents is None else [row(i) for i in all_incidents]
    active = sorted(
        (
            ActiveAssignment(
                actor_id=r.assignment.actor_id,
                incident_id=r.incident.incident_id,
                camera_id=r.incident.camera_id,
                table_id=r.incident.table_id,
                since_ms=r.assignment.acknowledged_at_ms,
            )
            for r in every
            if r.assignment is not None and r.assignment_active
        ),
        key=lambda a: (a.actor_id, a.since_ms, a.incident_id),
    )
    return SessionIncidents(
        session_id=session_id,
        run_id=incidents.run_id,
        camera_id=incidents.camera_id,
        timeline=incidents.timeline,
        performance=incidents.performance,
        incidents=rows,
        active_assignments=active,
        workflow=workflow_summary(every, as_of, verification_grace_ms),
    )
