/**
 * Cleaning workflow figures for the Manager (Stage 7; Stage 8B.1 MVP figures), from the replay
 * projection at its instant. Mirrors the API's `workflow` summary (domain.cleaning_workflow) so local replays
 * and shared API sessions report the same quantities. Only measured intervals are reported:
 * nothing here is hands-on cleaning time, sanitation or savings.
 */
import type { IncidentView, Projection } from './projection'

export interface Stats {
  count: number
  medianMs: number | null
  meanMs: number | null
}

/** Completions per unverified demo actor (Stage 8B.1). */
export interface ActorFigures {
  actorId: string
  actorVerified: boolean
  completed: number
}

export interface WorkflowFigures {
  atMs: number
  /** False (MVP): the employee's completion closes the task. True: camera verification after it. */
  cameraVerification: boolean
  alertsOpened: number
  /** MVP: tasks closed by an employee's "Mark as cleaned". */
  completed: number
  /** Closed because the camera saw the table clear before any employee completion. */
  closedByCamera: number
  /** Alerts for a visit already marked cleaned (not requests; left out of every figure). */
  repeatAlerts: number
  /** Alert to "Mark as cleaned" (button presses, not verified cleaning time). */
  alertToCompletion: Stats
  byActor: ActorFigures[]
  outstanding: number
  unassigned: number
  assigned: number
  awaitingVerification: number
  requiringReview: number
  verificationUnavailable: number
  /** Ended because guests sat down before clearing (counted in requiringReview). */
  reoccupied: number
  /** Ended because dirty monitoring was switched off: never a cleaning or a verification. */
  monitoringDisabled: number
  completions: { staffCompleted: number; cameraVerifiedAfterStaff: number; staffOnlyUnverified: number; cameraOnly: number }
  alertToClaim: Stats
  assignmentToCompletion: Stats
  completionToVerification: Stats
  /** Alert to camera-verified clearance. Not hands-on cleaning time. */
  alertToReady: Stats
  dirtyToReady: Stats
  /** Observed dirty classification to the alert. */
  dirtyToAlert: Stats
  /** Guests' arrival to departure (producer instants, contract 1.1). */
  occupancyDuration: Stats
  /** Departure to the first clear frame (camera-verified only). */
  dirtyDuration: Stats
  /** Departure to camera confirmation: guests leave until the table is ready (verified only). */
  turnaround: Stats
  /** Closed by the pipeline without a confirmed clear surface (counted in requiringReview). */
  unconfirmed: number
  graceMs: number | null
  source: 'api' | 'replay'
}

export function stats(values: number[]): Stats {
  if (values.length === 0) return { count: 0, medianMs: null, meanMs: null }
  const sorted = [...values].sort((a, b) => a - b)
  const mid = Math.floor(sorted.length / 2)
  const median = sorted.length % 2 ? sorted[mid]! : (sorted[mid - 1]! + sorted[mid]!) / 2
  return { count: values.length, medianMs: median, meanMs: values.reduce((a, b) => a + b, 0) / values.length }
}

function byActor(items: readonly IncidentView[]): ActorFigures[] {
  const counts = new Map<string, number>()
  for (const i of items) {
    if (i.completedAtMs === null) continue
    const who = i.completedBy ?? 'this browser'
    counts.set(who, (counts.get(who) ?? 0) + 1)
  }
  return [...counts.entries()]
    .map(([actorId, completed]) => ({ actorId, actorVerified: false, completed }))
    .sort((a, b) => b.completed - a.completed || (a.actorId < b.actorId ? -1 : 1))
}

export function workflowFromProjection(projection: Projection, graceMs: number | null = null): WorkflowFigures {
  // Repeat alerts are not requests of their own (same rule as the API).
  const items: IncidentView[] = projection.incidents.filter((i) => i.status !== 'repeat')
  const cameraVerification = projection.incidents.some((i) => i.cameraVerification)
  const status = items.map((i) => i.status)
  const v = items.map((i) => i.verification)
  const count = <T,>(list: T[], value: T) => list.filter((x) => x === value).length
  return {
    atMs: projection.atMs,
    cameraVerification,
    alertsOpened: items.length,
    completed: count(status, 'completed'),
    closedByCamera: items.filter((i) => i.status === 'resolved' && i.completedAtMs === null).length,
    repeatAlerts: projection.incidents.length - items.length,
    alertToCompletion: stats(items.flatMap((i) => (i.completedAtMs === null ? [] : [i.completedAtMs - i.openedAtMs]))),
    byActor: byActor(items),
    outstanding: status.filter((s) => s === 'open' || s === 'acknowledged' || s === 'review').length,
    unassigned: count(status, 'open'),
    assigned: count(status, 'acknowledged'),
    awaitingVerification: count(v, 'pending'),
    requiringReview: count(status, 'verify_review') + count(status, 'review') + count(status, 'reoccupied') + count(status, 'unconfirmed'),
    unconfirmed: count(status, 'unconfirmed'),
    verificationUnavailable: count(v, 'unavailable'),
    reoccupied: count(status, 'reoccupied'),
    monitoringDisabled: count(status, 'dismissed'),
    completions: {
      staffCompleted: items.filter((i) => i.completedAtMs !== null).length,
      cameraVerifiedAfterStaff: count(v, 'verified'),
      // Every staff completion without a camera-verified clearance (pending, review, unavailable,
      // monitoring switched off, reoccupied): the manual completion is kept, unverified.
      staffOnlyUnverified: items.filter((i) => i.completedAtMs !== null && i.verification !== 'verified').length,
      cameraOnly: count(v, 'camera_only'),
    },
    alertToClaim: stats(items.flatMap((i) => (i.acknowledgedAtMs === null ? [] : [i.acknowledgedAtMs - i.openedAtMs]))),
    assignmentToCompletion: stats(
      items.flatMap((i) => (i.acknowledgedAtMs === null || i.completedAtMs === null ? [] : [i.completedAtMs - i.acknowledgedAtMs])),
    ),
    completionToVerification: stats(
      items.flatMap((i) => (i.verification === 'verified' && i.completedAtMs !== null && i.resolvedAtMs !== null ? [i.resolvedAtMs - i.completedAtMs] : [])),
    ),
    alertToReady: stats(items.flatMap((i) => (i.resolvedAtMs !== null ? [i.resolvedAtMs - i.openedAtMs] : []))),
    // resolvedAtMs is set only by a camera-verified clearance, never by a dismissal.
    dirtyToReady: stats(items.flatMap((i) => (i.resolvedAtMs !== null && i.dirtySinceMs !== null ? [i.resolvedAtMs - i.dirtySinceMs] : []))),
    dirtyToAlert: stats(items.flatMap((i) => (i.dirtySinceMs !== null ? [i.openedAtMs - i.dirtySinceMs] : []))),
    occupancyDuration: stats(items.flatMap((i) => (i.occupancyMs !== null ? [i.occupancyMs] : []))),
    dirtyDuration: stats(items.flatMap((i) => (i.dirtyDurationMs !== null ? [i.dirtyDurationMs] : []))),
    turnaround: stats(items.flatMap((i) => (i.turnaroundMs !== null ? [i.turnaroundMs] : []))),
    graceMs,
    source: 'replay',
  }
}

/** The API's session summary in the same shape (only the fields the Manager shows). */
export function workflowFromApi(w: {
  as_of_ms: number
  camera_verification_enabled?: boolean
  completed?: number
  closed_by_camera?: number
  repeat_alerts?: number
  alert_to_completion?: { count: number; median_ms: number | null; mean_ms: number | null }
  completions_by_actor?: { actor_id: string; actor_verified: boolean; completed: number }[]
  verification_grace_ms: number
  alerts_opened: number
  outstanding: number
  unassigned: number
  assigned: number
  awaiting_verification: number
  requiring_review: number
  verification_unavailable: number
  completions: { staff_completed: number; camera_verified_after_staff: number; staff_only_unverified: number; camera_only: number }
  alert_to_claim: { count: number; median_ms: number | null; mean_ms: number | null }
  assignment_to_completion: { count: number; median_ms: number | null; mean_ms: number | null }
  completion_to_verification: { count: number; median_ms: number | null; mean_ms: number | null }
  alert_to_ready?: { count: number; median_ms: number | null; mean_ms: number | null }
  dirty_to_ready: { count: number; median_ms: number | null; mean_ms: number | null }
  dirty_to_alert?: { count: number; median_ms: number | null; mean_ms: number | null }
  reoccupied?: number
  monitoring_disabled?: number
  occupancy_duration?: { count: number; median_ms: number | null; mean_ms: number | null }
  dirty_duration?: { count: number; median_ms: number | null; mean_ms: number | null }
  turnaround?: { count: number; median_ms: number | null; mean_ms: number | null }
  unconfirmed?: number
}): WorkflowFigures {
  const none = { count: 0, median_ms: null, mean_ms: null }
  const s = (d: { count: number; median_ms: number | null; mean_ms: number | null }): Stats => ({ count: d.count, medianMs: d.median_ms, meanMs: d.mean_ms })
  return {
    atMs: w.as_of_ms,
    // An API that predates Stage 8B.1 always verified completions by camera.
    cameraVerification: w.camera_verification_enabled ?? true,
    alertsOpened: w.alerts_opened,
    completed: w.completed ?? 0,
    closedByCamera: w.closed_by_camera ?? w.completions.camera_only,
    repeatAlerts: w.repeat_alerts ?? 0,
    alertToCompletion: s(w.alert_to_completion ?? none),
    byActor: (w.completions_by_actor ?? []).map((a) => ({ actorId: a.actor_id, actorVerified: a.actor_verified, completed: a.completed })),
    outstanding: w.outstanding,
    unassigned: w.unassigned,
    assigned: w.assigned,
    awaitingVerification: w.awaiting_verification,
    requiringReview: w.requiring_review,
    verificationUnavailable: w.verification_unavailable,
    reoccupied: w.reoccupied ?? 0,
    monitoringDisabled: w.monitoring_disabled ?? 0,
    completions: {
      staffCompleted: w.completions.staff_completed,
      cameraVerifiedAfterStaff: w.completions.camera_verified_after_staff,
      staffOnlyUnverified: w.completions.staff_only_unverified,
      cameraOnly: w.completions.camera_only,
    },
    alertToClaim: s(w.alert_to_claim),
    assignmentToCompletion: s(w.assignment_to_completion),
    completionToVerification: s(w.completion_to_verification),
    alertToReady: s(w.alert_to_ready ?? none),
    dirtyToReady: s(w.dirty_to_ready),
    dirtyToAlert: s(w.dirty_to_alert ?? none),
    occupancyDuration: s(w.occupancy_duration ?? none),
    dirtyDuration: s(w.dirty_duration ?? none),
    turnaround: s(w.turnaround ?? none),
    unconfirmed: w.unconfirmed ?? 0,
    graceMs: w.verification_grace_ms,
    source: 'api',
  }
}
