"""Stage 7 cleaning workflow: staff completion and camera verification, kept apart.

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

Nothing here measures hands-on cleaning time, sanitation or savings.
"""

from collections.abc import Sequence
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field

from delever_visitors.domain.analytics.models import DurationStats
from delever_visitors.domain.tables import TableState

VerificationStatus = Literal[
    "not_completed", "pending", "verified", "review_required", "unavailable", "camera_only"
]

DEFAULT_VERIFICATION_GRACE_MS: Final = 30_000

WORKFLOW_NOTES: Final = (
    "Scope: this replay session's staff actions with recording_ts_ms <= as_of_ms, and camera "
    "events at or before as_of_ms. Ordinary analytics never include staff actions.",
    "Alert-to-claim and assignment-to-completion are times between button presses on the "
    "replay timeline. They are not hands-on cleaning time.",
    "Camera verified means the table pipeline reported a clear surface (cleaning_resolved). "
    "It does not verify sanitation.",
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
        "camera_only"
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
) -> CameraVerification:
    """Derive camera verification at `as_of_ms` (pure; inputs already cut at as_of_ms)."""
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
        description="Staff completion without a camera confirmation yet (pending, review or "
        "unavailable)."
    )
    camera_only: int = Field(description="Closed by the camera without a staff completion.")


class CleaningWorkflowSummary(_Model):
    as_of_ms: int
    verification_grace_ms: int = Field(description="Grace period for new completions.")
    alerts_opened: int
    outstanding: int = Field(
        description="Open alerts without a staff completion or camera resolution."
    )
    unassigned: int
    assigned: int
    awaiting_verification: int = Field(description="Completed, camera confirmation pending.")
    requiring_review: int = Field(
        description="Camera still dirty after the grace period, 'Still in use' or the "
        "pipeline's review_needed."
    )
    verification_unavailable: int
    completions: CompletionCounts
    alert_to_claim: DurationStats
    assignment_to_completion: DurationStats
    completion_to_verification: DurationStats
    alert_to_ready: DurationStats = Field(description="Alert to camera verification.")
    dirty_to_ready: DurationStats = Field(
        description="Observed dirty start to camera verification."
    )
    notes: list[str] = Field(default_factory=lambda: list(WORKFLOW_NOTES))
