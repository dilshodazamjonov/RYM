"""Staff actions on cleaning incidents inside a replay session (Stage 5B.2).

Concepts
--------
* **Replay session.** A shared demo replay of one run. Every staff action belongs to
  exactly one session; ordinary analytics never see actions. A fresh session starts
  clean, and reloading a session restores its actions.
* **Actions.** `acknowledge` ("I'll take it") assigns responsibility; the incident
  stays open. `still_in_use` ("Still in use") requests a review. Neither marks a
  table clean or resolves anything: only the table pipeline's `cleaning_resolved`
  does, and the camera events are never changed.
* **Recording time.** An action is recorded at the replay instant `recording_ts_ms`
  (the playhead) as well as at the server time `created_at`. Reading a session at
  `as_of_ms` shows only actions with `recording_ts_ms <= as_of_ms`, so rewinding
  hides later actions without deleting them.
* **Actors.** `actor_id` is a free demo label. There is no authentication yet, so
  every action carries `actor_verified: false`.
* **Completion.** `staff_completed` ("Mark as cleaned") records that the assigned
  employee finished. Stage 8B.1 (MVP, default): it closes the task at once
  (`completed`); later camera events never reopen or overwrite it, and are kept as
  camera facts. With camera verification switched on (Stage 7/8B) it only closes the
  assignment and the camera must confirm (see `domain.cleaning_workflow`). Producer
  events are never changed either way.
* **Repeat alerts.** A `cleaning_opened` on a table whose dirty episode an employee
  already marked cleaned in this session (no occupancy since that completion) is a
  repeat of the same visit (`repeat_alert`): it is not a new task and accepts no
  actions. A new occupancy and departure makes a genuinely new request.

Validity at `recording_ts_ms = T` (evaluated on the incident's own camera events
with `ts_ms <= T`):

* the incident must have been opened (`cleaning_opened` at or before T);
* it must not repeat a dirty episode already marked cleaned (`repeat_alert`);
* with camera verification off, nothing is accepted after a completion
  (`already_completed`);
* it must not have ended at or before T: camera-verified clearance
  (`already_resolved`), dirty monitoring switched off (`monitoring_disabled`) or
  guests sitting down before clearing (`reoccupied`, producer `review_needed`);
* each action type happens at most once per incident and session (a second claim
  by anyone is rejected; a retry with the same idempotency key returns the first);
* `staff_completed` needs a visible claim and must come from the claiming actor;
  after a completion, `still_in_use` is refused (`already_completed`);
* an action cannot be placed before a later action already recorded for the same
  incident in the session (`out_of_order`).
"""

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Final, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints

from delever_visitors.core.errors import DeleverVisitorsError
from delever_visitors.domain.cleaning_workflow import (
    CameraVerification,
    IncidentEnding,
    StaffCompletion,
    camera_state_at,
    verification_state,
)
from delever_visitors.domain.events import (
    CleaningDismissedEvent,
    CleaningOpenedEvent,
    CleaningResolvedEvent,
    Event,
    ReviewNeededEvent,
    TableStateEvent,
    is_confirmed_clearance,
    is_dismissal,
)
from delever_visitors.domain.primitives import Identifier, TimestampMs
from delever_visitors.domain.queries import event_sort_key
from delever_visitors.domain.tables import TableState

ActionType = Literal["acknowledge", "still_in_use", "staff_completed"]
StaffStatus = Literal[
    "not_open",
    "open_unassigned",
    "assigned",
    "review_requested",
    "staff_completed",
    "verification_review",
    "resolved",
    "reoccupied",
    "dismissed",
    "unconfirmed",
    "completed",
    "repeat_alert",
]

SessionId = Annotated[
    str, StringConstraints(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.:-]+$")
]
ActorId = Annotated[str, StringConstraints(min_length=1, max_length=128, pattern=r"^\S(.*\S)?$")]
IdempotencyKey = Annotated[str, StringConstraints(min_length=1, max_length=128, pattern=r"^\S+$")]
Note = Annotated[str, StringConstraints(min_length=1, max_length=500)]

ACTOR_NOTE: Final = "actor_id is an unverified demo label (no authentication yet)"


# --- Errors (mapped to HTTP by api.errors) ----------------------------------------------


class ReplaySessionNotFoundError(DeleverVisitorsError, LookupError):
    def __init__(self, run_id: str, session_id: str) -> None:
        self.run_id = run_id
        self.session_id = session_id
        super().__init__(f"Replay session {session_id!r} does not exist in run {run_id!r}")


class ReplaySessionConflictError(DeleverVisitorsError):
    def __init__(self, session_id: str) -> None:
        self.session_id = session_id
        super().__init__(f"Replay session {session_id!r} already belongs to another run")


class IncidentNotFoundError(DeleverVisitorsError, LookupError):
    def __init__(self, run_id: str, incident_id: str) -> None:
        self.run_id = run_id
        self.incident_id = incident_id
        super().__init__(f"Cleaning incident {incident_id!r} does not exist in run {run_id!r}")


class IncidentCameraMismatchError(DeleverVisitorsError, ValueError):
    def __init__(self, incident_id: str, camera_id: str, cameras: tuple[str, ...]) -> None:
        self.incident_id = incident_id
        self.camera_id = camera_id
        self.cameras = cameras
        super().__init__(f"Cleaning incident {incident_id!r} has no events on camera {camera_id!r}")


class InvalidIncidentActionError(DeleverVisitorsError):
    """The action is not allowed for the incident at that recording time."""

    def __init__(self, incident_id: str, reason: str, message: str, **details: object) -> None:
        self.incident_id = incident_id
        self.reason = reason
        self.details = {"reason": reason, **details}
        super().__init__(f"Incident {incident_id!r}: {message}")


class IdempotencyConflictError(DeleverVisitorsError):
    def __init__(self, session_id: str, idempotency_key: str) -> None:
        self.session_id = session_id
        self.idempotency_key = idempotency_key
        super().__init__(
            f"idempotency_key {idempotency_key!r} was already used in replay session "
            f"{session_id!r} for a different request"
        )


# --- Models -------------------------------------------------------------------------------


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ReplaySession(_Model):
    session_id: str
    run_id: str
    label: str | None
    created_at: AwareDatetime = Field(description="Server time the session was created.")


class ActionRequest(_Model):
    """What a client sends (the session and incident come from the path and body)."""

    session_id: SessionId
    camera_id: Identifier
    action_type: ActionType
    actor_id: ActorId = Field(description=ACTOR_NOTE)
    recording_ts_ms: TimestampMs = Field(description="Replay instant of the action (playhead).")
    idempotency_key: IdempotencyKey = Field(
        description="Client-chosen key; a retry with the same key and payload returns the "
        "first result, a different payload is rejected."
    )
    note: Note | None = None


class IncidentAction(_Model):
    action_id: str
    session_id: str
    run_id: str
    camera_id: str
    incident_id: str
    table_id: str = Field(description="Derived from the incident's events, never from the client.")
    action_type: ActionType
    actor_id: str
    actor_verified: bool = Field(description="Always false: there is no authentication yet.")
    recording_ts_ms: int
    idempotency_key: str
    note: str | None
    created_at: AwareDatetime = Field(description="Server time the action was stored.")
    verification_grace_ms: int | None = Field(
        default=None,
        description="staff_completed only: camera grace period in force when it was stored.",
    )


class StaffAssignment(_Model):
    action_id: str
    actor_id: str
    actor_verified: bool
    acknowledged_at_ms: int


class CoveringCompletion(_Model):
    """The earlier staff completion a repeat alert belongs to (same table, same visit)."""

    incident_id: str
    action_id: str
    actor_id: str
    actor_verified: bool
    completed_at_ms: int


class StaffReview(_Model):
    action_id: str
    actor_id: str
    actor_verified: bool
    requested_at_ms: int


class IncidentStaffState(_Model):
    """An incident at `as_of_ms`: camera facts plus this session's visible actions."""

    session_id: str
    run_id: str
    camera_id: str
    incident_id: str
    table_id: str
    as_of_ms: int
    staff_status: StaffStatus = Field(
        description="not_open | open_unassigned | assigned | review_requested | "
        "completed (MVP: marked cleaned, closed) | staff_completed (camera verification "
        "on: awaiting the camera) | verification_review | resolved | reoccupied | "
        "dismissed | unconfirmed | repeat_alert"
    )
    camera_verification_enabled: bool = Field(
        default=False,
        description="False (MVP): a staff completion closes the task. True: Stage 7/8B "
        "camera verification after a completion.",
    )
    opened_at_ms: int | None = Field(description="cleaning_opened ts_ms, if at or before as_of_ms.")
    resolved_at_ms: int | None = Field(
        description="cleaning_resolved ts_ms, if at or before as_of_ms."
    )
    producer_review_at_ms: int | None = Field(
        description="review_needed ts_ms from the table pipeline, if at or before as_of_ms "
        "(guests sat down before clearing; the incident ended)."
    )
    dismissed_at_ms: int | None = Field(
        default=None,
        description="When dirty monitoring was switched off for the table (incident ended "
        "without a cleaning), if at or before as_of_ms.",
    )
    elapsed_since_open_ms: int | None = Field(
        description="as_of_ms - opened_at_ms while open; null otherwise."
    )
    assignment: StaffAssignment | None
    assignment_active: bool = Field(
        description="A claim exists and is not closed by a staff completion or resolution."
    )
    staff_review: StaffReview | None
    completion: StaffCompletion | None
    verification: CameraVerification
    repeat_of: CoveringCompletion | None = Field(
        default=None,
        description="Set for a repeat alert: the earlier completion of the same visit.",
    )
    history: list[IncidentAction] = Field(
        description="Visible actions (recording_ts_ms <= as_of_ms), oldest first."
    )
    hidden_later_actions: int = Field(
        description="Actions of this session recorded after as_of_ms (hidden after a rewind)."
    )


class ActionResult(_Model):
    action: IncidentAction
    replayed: bool = Field(description="True when an identical earlier request was returned.")
    state: IncidentStaffState = Field(description="The incident at the action's recording time.")


# --- Pure rules -----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class IncidentFacts:
    """The incident's camera events (one camera), in (ts_ms, event_id) order."""

    run_id: str
    camera_id: str
    incident_id: str
    table_id: str
    events: tuple[Event, ...]
    # (ts_ms, state) of the table's camera states on this camera, in order (Stage 7).
    table_states: tuple[tuple[int, TableState], ...] = ()

    def first(self, kind: type[Event], as_of_ms: int | None = None) -> Event | None:
        for event in self.events:
            if isinstance(event, kind) and (as_of_ms is None or event.ts_ms <= as_of_ms):
                return event
        return None

    def ending(self, as_of_ms: int) -> tuple[str, Event] | None:
        """The first outcome at or before `as_of_ms`: `("resolved" | "dismissed" |
        "review" | "unconfirmed", event)`. Only a cleaning_resolved with reason
        sustained_clear_verified is "resolved"; a dismissal reason makes it "dismissed",
        any other reason "unconfirmed"."""
        for event in self.events:
            if event.ts_ms > as_of_ms:
                break
            if is_dismissal(event):
                return ("dismissed", event)
            if isinstance(event, CleaningResolvedEvent):
                return ("resolved" if is_confirmed_clearance(event) else "unconfirmed", event)
            if isinstance(event, ReviewNeededEvent):
                return ("review", event)
        return None


def incident_facts(
    run_id: str,
    incident_id: str,
    camera_id: str,
    events: Sequence[Event],
    table_events: Sequence[Event] = (),
) -> IncidentFacts:
    """Select the incident's events on `camera_id` (raises on unknown or foreign camera).

    `table_events` may hold the table's `table_state` events; those on this camera and
    table become `table_states` (used only for camera verification).
    """
    relevant = [
        e
        for e in events
        if isinstance(
            e,
            CleaningOpenedEvent
            | CleaningResolvedEvent
            | ReviewNeededEvent
            | CleaningDismissedEvent,
        )
        and e.incident_id == incident_id
    ]
    if not relevant:
        raise IncidentNotFoundError(run_id, incident_id)
    on_camera = sorted((e for e in relevant if e.camera_id == camera_id), key=event_sort_key)
    if not on_camera:
        raise IncidentCameraMismatchError(
            incident_id, camera_id, tuple(sorted({e.camera_id for e in relevant}))
        )
    table_id = str(on_camera[0].table_id)
    states = tuple(
        (e.ts_ms, e.state)
        for e in sorted(table_events, key=event_sort_key)
        if isinstance(e, TableStateEvent) and e.camera_id == camera_id and e.table_id == table_id
    )
    return IncidentFacts(run_id, camera_id, incident_id, table_id, tuple(on_camera), states)


def covering_completion(
    opened_at_ms: int | None,
    table_completions: Sequence[IncidentAction],
    table_states: Sequence[tuple[int, TableState]],
) -> CoveringCompletion | None:
    """The staff completion this alert repeats, if any (pure).

    `table_completions` are the session's `staff_completed` actions on *other* incidents
    of the same camera and table; `table_states` the table's `(ts_ms, state)` camera
    states in order. The alert repeats the latest completion at or before its opening
    when the table was never occupied after that completion: the same dirty episode
    (a camera dropout or a producer restart can re-raise it). Any occupancy in between
    is a new visit, so a new request.
    """
    if opened_at_ms is None:
        return None
    prior = [
        a
        for a in table_completions
        if a.action_type == "staff_completed" and a.recording_ts_ms <= opened_at_ms
    ]
    if not prior:
        return None
    latest = max(prior, key=lambda a: (a.recording_ts_ms, a.created_at, a.action_id))
    done = latest.recording_ts_ms
    state_at_completion = camera_state_at(table_states, done)
    if state_at_completion == TableState.OCCUPIED:
        return None
    if any(
        done < ts_ms <= opened_at_ms and state == TableState.OCCUPIED
        for ts_ms, state in table_states
    ):
        return None
    return CoveringCompletion(
        incident_id=latest.incident_id,
        action_id=latest.action_id,
        actor_id=latest.actor_id,
        actor_verified=latest.actor_verified,
        completed_at_ms=done,
    )


def request_fingerprint(run_id: str, incident_id: str, request: ActionRequest) -> str:
    """Stable hash of everything that defines a request (for idempotent retries)."""
    payload = {"run_id": run_id, "incident_id": incident_id, **request.model_dump(mode="json")}
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _already_completed(incident_id: str, prior: IncidentAction) -> InvalidIncidentActionError:
    return InvalidIncidentActionError(
        incident_id,
        "already_completed",
        "the task was already marked cleaned in this replay session",
        action_id=prior.action_id,
        actor_id=prior.actor_id,
        recording_ts_ms=prior.recording_ts_ms,
    )


def check_action(
    facts: IncidentFacts,
    existing: Sequence[IncidentAction],
    request: ActionRequest,
    *,
    camera_verification: bool = False,
    repeat_of: CoveringCompletion | None = None,
) -> None:
    """Raise `InvalidIncidentActionError` unless `request` is allowed (pure).

    `repeat_of` is the earlier completion this alert repeats (see `covering_completion`).
    """
    ts = request.recording_ts_ms
    opened = facts.first(CleaningOpenedEvent)
    if opened is None or opened.ts_ms > ts:
        raise InvalidIncidentActionError(
            facts.incident_id,
            "not_open",
            "the cleaning request is not open at this recording time",
            opened_at_ms=opened.ts_ms if opened else None,
            recording_ts_ms=ts,
        )
    if repeat_of is not None:
        raise InvalidIncidentActionError(
            facts.incident_id,
            "repeat_alert",
            "this table was already marked cleaned and nobody sat down since; this alert "
            "repeats the same visit",
            completed_incident_id=repeat_of.incident_id,
            actor_id=repeat_of.actor_id,
            completed_at_ms=repeat_of.completed_at_ms,
            recording_ts_ms=ts,
        )
    if not camera_verification:
        # MVP: the completion is the outcome; nothing after it, whatever the camera says.
        done = [a for a in existing if a.action_type == "staff_completed"]
        if done:
            raise _already_completed(facts.incident_id, done[0])
    ending = facts.ending(ts)
    if ending is not None:
        kind, event = ending
        reason, message = {
            "resolved": ("already_resolved", "the camera already confirmed the table clear"),
            "dismissed": (
                "monitoring_disabled",
                "dirty monitoring was switched off for this table; the request is closed",
            ),
            "review": (
                "reoccupied",
                "guests sat down before the table was cleared; the request ended and needs review",
            ),
            "unconfirmed": (
                "closed_unconfirmed",
                "the table pipeline closed the request without confirming a clear surface",
            ),
        }[kind]
        raise InvalidIncidentActionError(
            facts.incident_id,
            reason,
            message,
            ended_at_ms=event.ts_ms,
            resolved_at_ms=event.ts_ms if kind == "resolved" else None,
            recording_ts_ms=ts,
        )
    completed = [a for a in existing if a.action_type == "staff_completed"]
    if completed and request.action_type in ("still_in_use", "staff_completed"):
        raise _already_completed(facts.incident_id, completed[0])
    if request.action_type == "staff_completed":
        claim = next(
            (a for a in existing if a.action_type == "acknowledge" and a.recording_ts_ms <= ts),
            None,
        )
        if claim is None:
            raise InvalidIncidentActionError(
                facts.incident_id,
                "not_assigned",
                "only an assigned task can be marked cleaned; take it first",
                recording_ts_ms=ts,
            )
        if claim.actor_id != request.actor_id:
            raise InvalidIncidentActionError(
                facts.incident_id,
                "not_assignee",
                "the task is assigned to another staff member",
                actor_id=claim.actor_id,
                action_id=claim.action_id,
                recording_ts_ms=claim.recording_ts_ms,
            )
    same_type = [action for action in existing if action.action_type == request.action_type]
    if same_type:
        prior = same_type[0]
        reason = (
            "already_claimed"
            if request.action_type == "acknowledge"
            else "review_already_requested"
        )
        raise InvalidIncidentActionError(
            facts.incident_id,
            reason,
            f"{request.action_type} was already recorded in this replay session",
            action_id=prior.action_id,
            actor_id=prior.actor_id,
            recording_ts_ms=prior.recording_ts_ms,
        )
    later = [action for action in existing if action.recording_ts_ms > ts]
    if later:
        raise InvalidIncidentActionError(
            facts.incident_id,
            "out_of_order",
            "a later action is already recorded for this incident; start a new replay "
            "session to replay from an earlier time",
            later_recording_ts_ms=max(action.recording_ts_ms for action in later),
        )


def _history_key(action: IncidentAction) -> tuple[int, datetime, str]:
    return (action.recording_ts_ms, action.created_at, action.action_id)


def incident_state(
    facts: IncidentFacts,
    session_id: str,
    actions: Sequence[IncidentAction],
    as_of_ms: int,
    *,
    camera_verification: bool = False,
    repeat_of: CoveringCompletion | None = None,
) -> IncidentStaffState:
    """The incident at `as_of_ms` with the session's actions recorded up to then."""
    opened = facts.first(CleaningOpenedEvent, as_of_ms)
    ending = facts.ending(as_of_ms)
    kind = ending[0] if ending else None
    resolved = ending[1] if ending and kind == "resolved" else None
    dismissed = ending[1] if ending and kind == "dismissed" else None
    review = ending[1] if ending and kind == "review" else None
    ordered = sorted(actions, key=_history_key)
    visible = [action for action in ordered if action.recording_ts_ms <= as_of_ms]
    claim = next((a for a in visible if a.action_type == "acknowledge"), None)
    staff_review = next((a for a in visible if a.action_type == "still_in_use"), None)
    completion = completion_of(
        next((a for a in visible if a.action_type == "staff_completed"), None)
    )
    unconfirmed = ending[1] if ending and kind == "unconfirmed" else None
    ended: IncidentEnding | None = (
        "dismissed"
        if dismissed is not None
        else "review"
        if review is not None
        else "unconfirmed"
        if unconfirmed is not None
        else None
    )
    verification = verification_state(
        completion,
        resolved.ts_ms if resolved else None,
        camera_state_at(facts.table_states, as_of_ms),
        as_of_ms,
        ended=ended,
        camera_verification=camera_verification,
    )
    covered = repeat_of is not None and opened is not None
    status = staff_status_of(
        opened=opened is not None,
        resolved=resolved is not None,
        ended=ended,
        review=staff_review is not None,
        claimed=claim is not None,
        verification=verification,
        repeat=covered,
    )
    closed = ending is not None or covered or status == "completed"

    return IncidentStaffState(
        session_id=session_id,
        run_id=facts.run_id,
        camera_id=facts.camera_id,
        incident_id=facts.incident_id,
        table_id=facts.table_id,
        as_of_ms=as_of_ms,
        staff_status=status,
        camera_verification_enabled=camera_verification,
        opened_at_ms=opened.ts_ms if opened else None,
        resolved_at_ms=resolved.ts_ms if resolved else None,
        producer_review_at_ms=review.ts_ms if review else None,
        dismissed_at_ms=dismissed.ts_ms if dismissed else None,
        elapsed_since_open_ms=(
            as_of_ms - opened.ts_ms if opened is not None and not closed else None
        ),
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
        completion=completion,
        verification=verification,
        repeat_of=repeat_of if covered else None,
        staff_review=(
            StaffReview(
                action_id=staff_review.action_id,
                actor_id=staff_review.actor_id,
                actor_verified=staff_review.actor_verified,
                requested_at_ms=staff_review.recording_ts_ms,
            )
            if staff_review
            else None
        ),
        history=visible,
        hidden_later_actions=len(ordered) - len(visible),
    )


def completion_of(action: IncidentAction | None) -> StaffCompletion | None:
    """The `staff_completed` action as a completion record (None for anything else)."""
    if action is None or action.action_type != "staff_completed":
        return None
    grace = action.verification_grace_ms or 0
    return StaffCompletion(
        action_id=action.action_id,
        actor_id=action.actor_id,
        actor_verified=action.actor_verified,
        completed_at_ms=action.recording_ts_ms,
        verification_grace_ms=grace,
        verification_due_at_ms=action.recording_ts_ms + grace,
    )


def staff_status_of(
    *,
    opened: bool,
    resolved: bool,
    review: bool,
    claimed: bool,
    verification: CameraVerification,
    ended: IncidentEnding | None = None,
    repeat: bool = False,
) -> StaffStatus:
    """One status for the staff board.

    MVP (verification `not_required`): a staff completion is the outcome and wins over
    any later camera event. Otherwise the incident's camera outcome wins.
    `review` is the staff "Still in use" request (the incident stays open);
    `ended="review"` is the pipeline's review_needed (the incident ended).
    """
    if not opened:
        return "not_open"
    if repeat:
        return "repeat_alert"
    if verification.status == "not_required":
        return "completed"
    if resolved:
        return "resolved"
    if ended == "dismissed":
        return "dismissed"
    if ended == "review":
        return "reoccupied"
    if ended == "unconfirmed":
        return "unconfirmed"
    if verification.status == "review_required":
        return "verification_review"
    if verification.status in ("pending", "unavailable"):
        return "staff_completed"
    if review:
        return "review_requested"
    if claimed:
        return "assigned"
    return "open_unassigned"
