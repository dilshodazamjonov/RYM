/**
 * Cleaning workflow figures for the Manager (Stage 7), from the replay projection at its
 * instant. Mirrors the API's `workflow` summary (domain.cleaning_workflow) so local replays
 * and shared API sessions report the same quantities. Only measured intervals are reported:
 * nothing here is hands-on cleaning time, sanitation or savings.
 */
import type { IncidentView, Projection } from './projection'

export interface Stats {
  count: number
  medianMs: number | null
  meanMs: number | null
}

export interface WorkflowFigures {
  atMs: number
  alertsOpened: number
  outstanding: number
  unassigned: number
  assigned: number
  awaitingVerification: number
  requiringReview: number
  verificationUnavailable: number
  completions: { staffCompleted: number; cameraVerifiedAfterStaff: number; staffOnlyUnverified: number; cameraOnly: number }
  alertToClaim: Stats
  assignmentToCompletion: Stats
  completionToVerification: Stats
  dirtyToReady: Stats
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

export function workflowFromProjection(projection: Projection, graceMs: number | null = null): WorkflowFigures {
  const items: IncidentView[] = projection.incidents
  const status = items.map((i) => i.status)
  const v = items.map((i) => i.verification)
  const count = <T,>(list: T[], value: T) => list.filter((x) => x === value).length
  return {
    atMs: projection.atMs,
    alertsOpened: items.length,
    outstanding: status.filter((s) => s === 'open' || s === 'acknowledged' || s === 'review').length,
    unassigned: count(status, 'open'),
    assigned: count(status, 'acknowledged'),
    awaitingVerification: count(v, 'pending'),
    requiringReview: count(status, 'verify_review') + count(status, 'review'),
    verificationUnavailable: count(v, 'unavailable'),
    completions: {
      staffCompleted: items.filter((i) => i.completedAtMs !== null).length,
      cameraVerifiedAfterStaff: count(v, 'verified'),
      staffOnlyUnverified: v.filter((x) => x === 'pending' || x === 'review_required' || x === 'unavailable').length,
      cameraOnly: count(v, 'camera_only'),
    },
    alertToClaim: stats(items.flatMap((i) => (i.acknowledgedAtMs === null ? [] : [i.acknowledgedAtMs - i.openedAtMs]))),
    assignmentToCompletion: stats(
      items.flatMap((i) => (i.acknowledgedAtMs === null || i.completedAtMs === null ? [] : [i.completedAtMs - i.acknowledgedAtMs])),
    ),
    completionToVerification: stats(
      items.flatMap((i) => (i.verification === 'verified' && i.completedAtMs !== null && i.resolvedAtMs !== null ? [i.resolvedAtMs - i.completedAtMs] : [])),
    ),
    dirtyToReady: stats(items.flatMap((i) => (i.resolvedAtMs !== null && i.dirtySinceMs !== null ? [i.resolvedAtMs - i.dirtySinceMs] : []))),
    graceMs,
    source: 'replay',
  }
}

/** The API's session summary in the same shape (only the fields the Manager shows). */
export function workflowFromApi(w: {
  as_of_ms: number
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
  dirty_to_ready: { count: number; median_ms: number | null; mean_ms: number | null }
}): WorkflowFigures {
  const s = (d: { count: number; median_ms: number | null; mean_ms: number | null }): Stats => ({ count: d.count, medianMs: d.median_ms, meanMs: d.mean_ms })
  return {
    atMs: w.as_of_ms,
    alertsOpened: w.alerts_opened,
    outstanding: w.outstanding,
    unassigned: w.unassigned,
    assigned: w.assigned,
    awaitingVerification: w.awaiting_verification,
    requiringReview: w.requiring_review,
    verificationUnavailable: w.verification_unavailable,
    completions: {
      staffCompleted: w.completions.staff_completed,
      cameraVerifiedAfterStaff: w.completions.camera_verified_after_staff,
      staffOnlyUnverified: w.completions.staff_only_unverified,
      cameraOnly: w.completions.camera_only,
    },
    alertToClaim: s(w.alert_to_claim),
    assignmentToCompletion: s(w.assignment_to_completion),
    completionToVerification: s(w.completion_to_verification),
    dirtyToReady: s(w.dirty_to_ready),
    graceMs: w.verification_grace_ms,
    source: 'api',
  }
}
