"""Staff board: the replay-time incident projection plus one session's staff actions.

The incident list is exactly the Stage 5B.1 projection at `as_of_ms`; the session
adds only who took responsibility and who asked for a review, using actions with
`recording_ts_ms <= as_of_ms`. Producer events are never modified.
"""

from collections.abc import Sequence

from pydantic import BaseModel, ConfigDict, Field

from delever_visitors.domain.actions import (
    ACTOR_NOTE,
    IncidentAction,
    StaffAssignment,
    StaffReview,
    StaffStatus,
)
from delever_visitors.domain.analytics.models import (
    CleaningIncident,
    CleaningPerformance,
    IncidentsAnalytics,
    Timeline,
)


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class BoardIncident(_Model):
    incident: CleaningIncident
    staff_status: StaffStatus
    assignment: StaffAssignment | None
    staff_review: StaffReview | None
    visible_actions: int
    hidden_later_actions: int


class SessionIncidents(_Model):
    session_id: str
    run_id: str
    camera_id: str | None
    timeline: Timeline
    performance: CleaningPerformance = Field(
        description="Camera-event performance (staff actions never change it)."
    )
    incidents: list[BoardIncident]
    actor_note: str = ACTOR_NOTE


def session_board(
    session_id: str, incidents: IncidentsAnalytics, actions: Sequence[IncidentAction]
) -> SessionIncidents:
    as_of = incidents.timeline.as_of_ms
    rows: list[BoardIncident] = []
    for incident in incidents.incidents:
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
        status: StaffStatus
        if incident.status == "resolved":
            status = "resolved"
        elif review is not None or incident.status == "review":
            status = "review_requested"
        elif claim is not None:
            status = "assigned"
        else:
            status = "open_unassigned"
        rows.append(
            BoardIncident(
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
                visible_actions=len(visible),
                hidden_later_actions=len(mine) - len(visible),
            )
        )
    return SessionIncidents(
        session_id=session_id,
        run_id=incidents.run_id,
        camera_id=incidents.camera_id,
        timeline=incidents.timeline,
        performance=incidents.performance,
        incidents=rows,
    )
