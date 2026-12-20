"""Cleaning workflow: staff completion, and (optionally) camera verification kept apart.

Stage 8B.1 (MVP, the default)
-----------------------------
The camera finds vacated dirty tables and raises the alert; the employee's "Mark as
cleaned" is the operational outcome. A completion closes the task at once
(`staff_status = "completed"`, verification `not_required`): later camera events on the
incident (a resolution, a review_needed, a dismissal) are kept as raw camera facts and
never reopen, duplicate or overwrite the completion. Before a completion, the camera's
outcomes still end the task (monitoring switched off, guests sitting down, the camera
seeing the table clear first), so those safeguards are unchanged.

Camera verification after a completion (Stage 7/8B, below) is kept for future use behind
the `enable_camera_verification` setting, off by default.

Stage 7/8B rules (camera verification switched on)
--------------------------------------------------

Flow of one table, each step from its own source:

    occupied -> dirty ("needs cleaning")            camera (table_state events)
    cleaning_opened ("alert")                       camera (table pipeline)
    acknowledge ("I'll take it", "assigned")        staff action in a replay session
    staff_completed ("Mark as cleaned")             staff action in a replay session
    cleaning_resolved ("camera verified")           camera (table pipeline)

Rules
-----
* A staff completion never resolves the incident and never changes a camera event.
  It closes the employee's assignment at once (`assignment_active` becomes false).
* Camera verification is *derived* at the playhead from immutable inputs only: the
  stored completion (with the grace period that was in force when it was stored) and
  the camera's events at or before `as_of_ms`. Reading never writes, so polling,
  rewinding and replaying give the same answer every time.
* After `completed_at_ms + verification_grace_ms` without a camera resolution, while the
  camera still reports the table as not clear (dirty or occupied), a review request exists
  (`review_required`). A table the camera already sees as clear keeps waiting for the
  pipeline's confirmation instead. It is cleared if the camera later confirms the
  table clear (`verified`, with `review_since_ms` kept for the audit trail).
* When the camera cannot see the table at `as_of_ms` (latest table state `unknown`, or
  no table state at all), the manual completion stands and verification is
  `unavailable`; no review is raised for a table the camera cannot see.
* A camera resolution before any staff completion closes the task by itself
  (`camera_only`); a later "Mark as cleaned" is refused as `already_resolved`.
* Stage 8B: only `cleaning_resolved` (sustained visible clearance) verifies anything.
  If dirty monitoring is switched off the incident is *dismissed*
  (`monitoring_disabled`), and if guests sit down before clearing it ends with a
  review (`reoccupied`). Neither is a verification; a staff completion made before
  either is kept as an unverified manual completion.

Nothing here measures hands-on cleaning time, sanitation or savings.
"""

from collections.abc import Sequence
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field

from delever_visitors.domain.analytics.models import DurationStats
from delever_visitors.domain.tables import TableState

VerificationStatus = Literal[
    "not_completed",
    "pending",
    "verified",
    "review_required",
    "unavailable",
    "camera_only",
    "monitoring_disabled",
    "reoccupied",
    "not_confirmed",
    "not_required",
]
IncidentEnding = Literal["dismissed", "review", "unconfirmed"]

DEFAULT_VERIFICATION_GRACE_MS: Final = 30_000

MVP_WORKFLOW_NOTES: Final = (
    "Scope: this replay session's staff actions with recording_ts_ms <= as_of_ms, and camera "
    "events at or before as_of_ms. Ordinary analytics never include staff actions.",
    "Completed means an employee pressed 'Mark as cleaned'. The camera does not verify it "
    "(camera verification is switched off); it is not verified physical cleaning time.",
    "Response, claim-to-completion and alert-to-completion are times between the alert and "
    "button presses on the replay timeline. Missing presses leave a figure unavailable.",
    "Actor ids are unverified demo labels; no savings or labour figures are derived.",
)

WORKFLOW_NOTES: Final = (
    "Scope: this replay session's staff actions with recording_ts_ms <= as_of_ms, and camera "
    "events at or before as_of_ms. Ordinary analytics never include staff actions.",
    "Alert-to-claim and assignment-to-completion are times between button presses on the "
    "replay timeline. They are not hands-on cleaning time.",
    "Camera verified means the table pipeline reported sustained visible clearance "
    "(cleaning_resolved). It does not verify sanitation. Switching dirty monitoring off "
    "(dismissed) and guests sitting down before clearing (review) never count as verified.",
    "Dirty-to-ready uses camera-verified incidents whose dirty start was observed.",
    "Actor ids are unverified demo labels; no savings or labour figures are derived.",
)


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class StaffCompletion(_Model):
    action_id: str
    actor_id: str
    actor_verified: bool
    completed_at_ms: int = Field(description="Replay instant of the 'Mark as cleaned' press.")
    verification_grace_ms: int = Field(
        description="Grace period stored with the completion (configuration at that time)."
    )
    verification_due_at_ms: int = Field(description="completed_at_ms + verification_grace_ms.")


class CameraVerification(_Model):
    status: VerificationStatus = Field(
        description="not_completed | pending | verified | review_required | unavailable | "
        "camera_only | monitoring_disabled | reoccupied | not_confirmed | not_required "
        "(camera verification switched off: the staff completion closed the task)"
    )
    camera_state: TableState | None = Field(
        description="The table's latest camera state at as_of_ms; null when never observed."
    )
    verified_at_ms: int | None = Field(description="cleaning_resolved ts_ms, if any.")
    due_at_ms: int | None = Field(description="Verification deadline after a completion.")
    review_since_ms: int | None = Field(
        description="When a review became required (kept after a late verification)."
    )
    completion_to_verification_ms: int | None
    reason: str


def verification_state(
    completion: StaffCompletion | None,
    resolved_at_ms: int | None,
    camera_state: TableState | None,
    as_of_ms: int,
    *,
    ended: IncidentEnding | None = None,
    camera_verification: bool = False,
) -> CameraVerification:
    """Derive camera verification at `as_of_ms` (pure; inputs already cut at as_of_ms).

    `ended` is how a not-resolved incident ended at or before as_of_ms, if it did.
    With `camera_verification` off (the MVP default) a staff completion is final: it is
    `not_required`, whatever the camera reports later.
    """
    if completion is not None and not camera_verification:
        return CameraVerification(
            status="not_required",
            camera_state=camera_state,
            verified_at_ms=None,
            due_at_ms=None,
            review_since_ms=None,
            completion_to_verification_ms=None,
            reason="Marked cleaned by staff; the task is closed. Camera verification is "
            "switched off.",
        )
    if resolved_at_ms is None and ended is not None:
        due = completion.verification_due_at_ms if completion else None
        if ended == "dismissed":
            return CameraVerification(
                status="monitoring_disabled",
                camera_state=camera_state,
                verified_at_ms=None,
                due_at_ms=due,
                review_since_ms=None,
                completion_to_verification_ms=None,
                reason="Dirty monitoring was switched off for this table. Nothing was verified"
                + ("; the manual completion stands unverified." if completion else "."),
            )
        if ended == "unconfirmed":
            return CameraVerification(
                status="not_confirmed",
                camera_state=camera_state,
                verified_at_ms=None,
                due_at_ms=due,
                review_since_ms=None,
                completion_to_verification_ms=None,
                reason="The table pipeline closed the request without confirming a sustained "
                "clear surface. Needs review"
                + ("; the manual completion stands unverified." if completion else "."),
            )
        return CameraVerification(
            status="reoccupied",
            camera_state=camera_state,
            verified_at_ms=None,
            due_at_ms=due,
            review_since_ms=None,
            completion_to_verification_ms=None,
            reason="Guests sat down before the camera saw a clear table. Needs review"
            + ("; the manual completion stands unverified." if completion else "."),
        )
    if completion is None:
        if resolved_at_ms is not None:
            return CameraVerification(
                status="camera_only",
                camera_state=camera_state,
                verified_at_ms=resolved_at_ms,
                due_at_ms=None,
                review_since_ms=None,
                completion_to_verification_ms=None,
                reason="The camera confirmed a clear surface before any staff completion.",
            )
        return CameraVerification(
            status="not_completed",
            camera_state=camera_state,
            verified_at_ms=None,
            due_at_ms=None,
            review_since_ms=None,
            completion_to_verification_ms=None,
            reason="No staff completion yet.",
        )
    due = completion.verification_due_at_ms
    if resolved_at_ms is not None:
        late = resolved_at_ms > due
        return CameraVerification(
            status="verified",
            camera_state=camera_state,
            verified_at_ms=resolved_at_ms,
            due_at_ms=due,
            review_since_ms=due if late else None,
            completion_to_verification_ms=resolved_at_ms - completion.completed_at_ms,
            reason=(
                "Camera confirmed a clear surface after the grace period; the review is closed."
                if late
                else "Camera confirmed a clear surface within the grace period."
            ),
        )
    if camera_state is None or camera_state == "unknown":
        return CameraVerification(
            status="unavailable",
            camera_state=camera_state,
            verified_at_ms=None,
            due_at_ms=due,
            review_since_ms=None,
            completion_to_verification_ms=None,
            reason="The camera cannot see this table now; the manual completion stands unverified.",
        )
    if as_of_ms < due or camera_state == "clear":
        # A clear table without the pipeline's confirmation yet is waiting, not a review.
        return CameraVerification(
            status="pending",
            camera_state=camera_state,
            verified_at_ms=None,
            due_at_ms=due,
            review_since_ms=None,
            completion_to_verification_ms=None,
            reason=(
                "The camera sees a clear table; waiting for its confirmation."
                if camera_state == "clear"
                else "Waiting for the camera to confirm a clear surface."
            ),
        )
    return CameraVerification(
        status="review_required",
        camera_state=camera_state,
        verified_at_ms=None,
        due_at_ms=due,
        review_since_ms=due,
        completion_to_verification_ms=None,
        reason=f"Marked cleaned, but the camera still reports '{camera_state}' after the "
        "grace period. Check the table.",
    )


def camera_state_at(states: Sequence[tuple[int, TableState]], as_of_ms: int) -> TableState | None:
    """Latest table state at or before `as_of_ms` from `(ts_ms, state)` pairs in order."""
    current: TableState | None = None
    for ts_ms, state in states:
        if ts_ms > as_of_ms:
            break
        current = state
    return current


# --- Manager summary -----------------------------------------------------------------------


class CompletionCounts(_Model):
    staff_completed: int = Field(description="Incidents with a visible staff completion.")
    camera_verified_after_staff: int = Field(
        description="Staff completion later confirmed by the camera."
    )
    staff_only_unverified: int = Field(
        description="Staff completion without a camera confirmation (pending, review, "
        "unavailable, monitoring disabled or reoccupied)."
    )
    camera_only: int = Field(description="Closed by the camera without a staff completion.")


class ActorCompletions(_Model):
    actor_id: str = Field(description="Unverified demo label of the employee.")
    actor_verified: bool = Field(description="Always false: there is no authentication yet.")
    completed: int = Field(description="Tasks this actor marked cleaned in the session.")
    claim_to_completion: DurationStats
    alert_to_completion: DurationStats


class CleaningWorkflowSummary(_Model):
    as_of_ms: int
    camera_verification_enabled: bool = Field(
        default=False,
        description="False (MVP): a staff completion closes the task. True: Stage 7/8B "
        "camera verification after a completion.",
    )
    verification_grace_ms: int = Field(description="Grace period for new completions.")
    alerts_opened: int
    outstanding: int = Field(
        description="Open requests: needs cleaning, in progress, or 'Still in use' (open)."
    )
    completed: int = Field(
        default=0,
        description="Tasks closed by an employee's 'Mark as cleaned' (camera verification off; "
        "with it on, see completions).",
    )
    closed_by_camera: int = Field(
        default=0,
        description="Closed because the camera confirmed a clear table before any employee "
        "completion (no staff completion is counted).",
    )
    repeat_alerts: int = Field(
        default=0,
        description="Alerts for a dirty episode an employee had already marked cleaned (no new "
        "occupancy in between): never reopened, never counted as outstanding or completed.",
    )
    unassigned: int
    assigned: int
    awaiting_verification: int = Field(description="Completed, camera confirmation pending.")
    requiring_review: int = Field(
        description="Camera still dirty after the grace period, 'Still in use' or the "
        "pipeline's review_needed."
    )
    verification_unavailable: int
    reoccupied: int = Field(
        default=0, description="Ended because guests sat down before clearing (needs review)."
    )
    monitoring_disabled: int = Field(
        default=0, description="Dismissed because dirty monitoring was switched off."
    )
    unconfirmed: int = Field(
        default=0,
        description="Closed by the pipeline without the sustained_clear_verified reason "
        "(counted in requiring_review).",
    )
    completions: CompletionCounts
    alert_to_claim: DurationStats
    assignment_to_completion: DurationStats
    alert_to_completion: DurationStats = Field(
        description="Alert to the employee's 'Mark as cleaned' (button presses, not "
        "verified physical cleaning time).",
    )
    completions_by_actor: list[ActorCompletions] = Field(
        default_factory=list,
        description="Staff completions per unverified demo actor in this session.",
    )
    completion_to_verification: DurationStats
    alert_to_ready: DurationStats = Field(
        description="Alert to camera verification (camera-verified incidents only)."
    )
    dirty_to_ready: DurationStats = Field(
        description="Observed dirty classification to camera verification."
    )
    departure_to_dirty: DurationStats = Field(
        description="Guest departure (producer departure_ms) to dirty classification.",
    )
    occupancy_duration: DurationStats = Field(
        description="Guests' arrival to departure before an alert (producer instants)."
    )
    dirty_duration: DurationStats = Field(
        description="Departure to the first clear frame (camera-verified incidents)."
    )
    turnaround: DurationStats = Field(
        description="Departure to camera confirmation: the table is ready again."
    )
    dirty_to_alert: DurationStats = Field(
        description="Observed dirty classification to the alert (run timeline, includes "
        "time the camera could not see the table).",
    )
    notes: list[str] = Field(default_factory=lambda: list(WORKFLOW_NOTES))
