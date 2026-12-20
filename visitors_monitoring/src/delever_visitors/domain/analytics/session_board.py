"""Staff board: the replay-time incident projection plus one session's staff actions.

The incident list is exactly the Stage 5B.1 projection at `as_of_ms`; the session
adds who took responsibility, who asked for a review and who marked the table
cleaned, using actions with `recording_ts_ms <= as_of_ms`. Stage 8B.1 (MVP, default):
the completion closes the task; with camera verification switched on, verification is
derived from the camera's own events (Stage 7, see `domain.cleaning_workflow`). A repeat
alert for a dirty episode already marked cleaned is never a new task. Producer events
are never modified.
"""

from collections.abc import Mapping, Sequence

from pydantic import BaseModel, ConfigDict, Field

from delever_visitors.domain.actions import (
    ACTOR_NOTE,
    CoveringCompletion,
    IncidentAction,
    StaffAssignment,
    StaffReview,
    StaffStatus,
    completion_of,
    covering_completion,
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
    MVP_WORKFLOW_NOTES,
    WORKFLOW_NOTES,
    ActorCompletions,
    CameraVerification,
    CleaningWorkflowSummary,
    CompletionCounts,
    IncidentEnding,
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
    repeat_of: CoveringCompletion | None = Field(
        default=None,
        description="Repeat alert: the earlier completion of the same visit on this table.",
    )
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
    camera_verification_enabled: bool = Field(
        default=False,
        description="False (MVP): 'Mark as cleaned' closes the task. True: Stage 7/8B camera "
        "verification after a completion.",
    )
    actor_note: str = ACTOR_NOTE


TableStates = Mapping[tuple[str, str], TableState | None]
TableHistories = Mapping[tuple[str, str], Sequence[tuple[int, TableState]]]


def repeat_alerts(
    incidents: Sequence[CleaningIncident],
    actions: Sequence[IncidentAction],
    histories: TableHistories,
    as_of: int,
) -> dict[tuple[str, str], CoveringCompletion]:
    """`(camera_id, incident_id)` -> the earlier completion each repeat alert belongs to."""
    completions = [
        a for a in actions if a.action_type == "staff_completed" and a.recording_ts_ms <= as_of
    ]
    found: dict[tuple[str, str], CoveringCompletion] = {}
    for incident in incidents:
        others = [
            a
            for a in completions
            if a.camera_id == incident.camera_id
            and a.table_id == incident.table_id
            and a.incident_id != incident.incident_id
        ]
        if not others:
            continue
        cover = covering_completion(
            incident.opened_at_ms,
            others,
            histories.get((incident.camera_id, incident.table_id), ()),
        )
        if cover is not None:
            found[(incident.camera_id, incident.incident_id)] = cover
    return found


def _board_row(
    incident: CleaningIncident,
    actions: Sequence[IncidentAction],
    camera_state: TableState | None,
    as_of: int,
    *,
    camera_verification: bool = False,
    repeat_of: CoveringCompletion | None = None,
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
    ended: IncidentEnding | None = (
        "dismissed"
        if incident.status == "dismissed"
        else "review"
        if incident.status == "review"
        else "unconfirmed"
        if incident.status == "unconfirmed"
        else None
    )
    verification = verification_state(
        completion,
        incident.resolved_at_ms if resolved else None,
        camera_state,
        as_of,
        ended=ended,
        camera_verification=camera_verification,
    )
    # Every projected incident is listed (as in 5B.1, even one whose opening is missing).
    status = staff_status_of(
        opened=True,
        resolved=resolved,
        ended=ended,
        review=review is not None,
        claimed=claim is not None,
        verification=verification,
        repeat=repeat_of is not None,
    )
    closed = status in ("completed", "repeat_alert") or not incident.active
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
        assignment_active=claim is not None and completion is None and not closed,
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
        repeat_of=repeat_of,
        visible_actions=len(visible),
        hidden_later_actions=len(mine) - len(visible),
    )


def workflow_summary(
    rows: Sequence[BoardIncident],
    as_of: int,
    grace_ms: int,
    *,
    camera_verification: bool = False,
) -> CleaningWorkflowSummary:
    """Manager metrics from board rows at `as_of` (only measured intervals).

    Repeat alerts are not requests of their own: they are left out of every figure and
    only counted in `repeat_alerts`.
    """
    repeats = sum(r.staff_status == "repeat_alert" for r in rows)
    opened = [
        r for r in rows if r.incident.opened_at_ms is not None and r.staff_status != "repeat_alert"
    ]
    alert_to_claim: list[int] = []
    to_completion: list[int] = []
    alert_to_completion: list[int] = []
    per_actor: dict[str, tuple[bool, list[int], list[int], list[int]]] = {}
    to_verification: list[int] = []
    alert_to_ready: list[int] = []
    dirty_to_ready: list[int] = []
    departure_to_dirty: list[int] = []
    dirty_to_alert: list[int] = []
    occupancy: list[int] = []
    dirty_duration: list[int] = []
    turnaround: list[int] = []
    for r in opened:
        inc = r.incident
        opened_at = inc.opened_at_ms
        assert opened_at is not None
        if inc.departure_to_dirty_ms is not None:
            departure_to_dirty.append(inc.departure_to_dirty_ms)
        if inc.occupancy_duration_ms is not None:
            occupancy.append(inc.occupancy_duration_ms)
        if inc.status == "resolved" and inc.dirty_duration_ms is not None:
            dirty_duration.append(inc.dirty_duration_ms)
        if inc.status == "resolved" and inc.turnaround_ms is not None:
            turnaround.append(inc.turnaround_ms)
        if inc.dirty_to_open_ms is not None and inc.dirty_start_observed:
            dirty_to_alert.append(inc.dirty_to_open_ms)
        if r.assignment is not None:
            alert_to_claim.append(r.assignment.acknowledged_at_ms - opened_at)
            if r.completion is not None:
                to_completion.append(r.completion.completed_at_ms - r.assignment.acknowledged_at_ms)
        if r.completion is not None:
            done = r.completion
            alert_to_completion.append(done.completed_at_ms - opened_at)
            entry = per_actor.setdefault(done.actor_id, (done.actor_verified, [], [], []))
            entry[1].append(1)
            entry[3].append(done.completed_at_ms - opened_at)
            if r.assignment is not None:
                entry[2].append(done.completed_at_ms - r.assignment.acknowledged_at_ms)
        if r.verification.completion_to_verification_ms is not None:
            to_verification.append(r.verification.completion_to_verification_ms)
        # Only camera-verified clearance counts as ready; dismissals and reviews never do.
        if inc.status == "resolved" and inc.resolved_at_ms is not None:
            alert_to_ready.append(inc.resolved_at_ms - opened_at)
            if inc.dirty_to_resolution_ms is not None and inc.dirty_start_observed:
                dirty_to_ready.append(inc.dirty_to_resolution_ms)
    status = [r.staff_status for r in opened]
    vstat = [r.verification.status for r in opened]
    by_actor = [
        ActorCompletions(
            actor_id=actor,
            actor_verified=verified,
            completed=len(counted),
            claim_to_completion=duration_stats(claims),
            alert_to_completion=duration_stats(alerts),
        )
        for actor, (verified, counted, claims, alerts) in per_actor.items()
    ]
    by_actor.sort(key=lambda a: (-a.completed, a.actor_id))
    return CleaningWorkflowSummary(
        as_of_ms=as_of,
        camera_verification_enabled=camera_verification,
        verification_grace_ms=grace_ms,
        alerts_opened=len(opened),
        outstanding=sum(s in ("open_unassigned", "assigned", "review_requested") for s in status),
        completed=status.count("completed"),
        closed_by_camera=vstat.count("camera_only"),
        repeat_alerts=repeats,
        unassigned=status.count("open_unassigned"),
        assigned=status.count("assigned"),
        awaiting_verification=vstat.count("pending"),
        requiring_review=status.count("verification_review")
        + status.count("review_requested")
        + status.count("reoccupied")
        + status.count("unconfirmed"),
        verification_unavailable=vstat.count("unavailable"),
        reoccupied=status.count("reoccupied"),
        monitoring_disabled=status.count("dismissed"),
        unconfirmed=status.count("unconfirmed"),
        completions=CompletionCounts(
            staff_completed=sum(r.completion is not None for r in opened),
            camera_verified_after_staff=vstat.count("verified"),
            staff_only_unverified=sum(
                r.completion is not None and r.verification.status != "verified" for r in opened
            ),
            camera_only=vstat.count("camera_only"),
        ),
        alert_to_claim=duration_stats(alert_to_claim),
        assignment_to_completion=duration_stats(to_completion),
        alert_to_completion=duration_stats(alert_to_completion),
        completions_by_actor=by_actor,
        completion_to_verification=duration_stats(to_verification),
        alert_to_ready=duration_stats(alert_to_ready),
        dirty_to_ready=duration_stats(dirty_to_ready),
        departure_to_dirty=duration_stats(departure_to_dirty),
        occupancy_duration=duration_stats(occupancy),
        dirty_duration=duration_stats(dirty_duration),
        turnaround=duration_stats(turnaround),
        dirty_to_alert=duration_stats(dirty_to_alert),
        notes=list(WORKFLOW_NOTES if camera_verification else MVP_WORKFLOW_NOTES),
    )


def session_board(
    session_id: str,
    incidents: IncidentsAnalytics,
    actions: Sequence[IncidentAction],
    *,
    table_states: TableStates | None = None,
    table_histories: TableHistories | None = None,
    all_incidents: Sequence[CleaningIncident] | None = None,
    verification_grace_ms: int = 0,
    camera_verification: bool = False,
) -> SessionIncidents:
    """Board rows for `incidents` (possibly status-filtered).

    `all_incidents` (default: the same list) feeds the workflow summary and the active
    assignments, so a status filter never changes the manager figures. `table_states`
    maps `(camera_id, table_id)` to the camera's latest state at as_of (None = never
    observed); a missing entry means the camera cannot verify that table.
    `table_histories` maps `(camera_id, table_id)` to its `(ts_ms, state)` camera states
    up to as_of, used to tell a repeat alert (same visit) from a new request.
    """
    as_of = incidents.timeline.as_of_ms
    states = table_states or {}
    scope = list(incidents.incidents if all_incidents is None else all_incidents)
    repeats = repeat_alerts(scope, actions, table_histories or {}, as_of)

    def row(incident: CleaningIncident) -> BoardIncident:
        state = states.get((incident.camera_id, incident.table_id))
        return _board_row(
            incident,
            actions,
            state,
            as_of,
            camera_verification=camera_verification,
            repeat_of=repeats.get((incident.camera_id, incident.incident_id)),
        )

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
        workflow=workflow_summary(
            every, as_of, verification_grace_ms, camera_verification=camera_verification
        ),
        camera_verification_enabled=camera_verification,
    )
