/**
 * Event projection: the single source of truth for every screen.
 *
 * `project(timeline, atMs, actions)` applies every event with ts_ms <= atMs in
 * (ts_ms, event_id) order and returns table and incident views. It is a pure
 * function, so seeking backward, restarting or switching views can never leave
 * stale state behind. It does not re-implement the CV state machine: incidents
 * open and close only on producer `cleaning_*` / `review_needed` events.
 */
import {
  incidentKey,
  isTableEvent,
  tableKey,
  type CleaningOpenedEvent,
  type TableState,
} from './events'
import { countAtOrBefore, type Diagnostic, type Timeline } from './timeline'

export type StaffActionKind = 'acknowledge' | 'still_in_use' | 'staff_completed'

/** Default camera grace period after "Mark as cleaned" for browser-local replays (the API stores its own). */
export const DEFAULT_VERIFICATION_GRACE_MS = 30_000

/** A local, demo-only staff interaction placed on the replay timeline. */
export interface StaffAction {
  incidentKey: string
  kind: StaffActionKind
  atMs: number
  seq: number
  /** Demo label of who pressed the button (unverified). */
  actor?: string
  /** True when the action is confirmed by the shared API session, false when browser-local. */
  shared?: boolean
  /** staff_completed only: camera grace period stored with the completion. */
  graceMs?: number
}

/**
 * open: alert, nobody assigned · acknowledged: assigned · review: "Still in use" or the
 * pipeline's review_needed · completed: staff marked it cleaned, the camera has not confirmed
 * yet (or cannot see the table) · verify_review: marked cleaned but the camera still reports
 * it not clear after the grace period · resolved: the camera confirmed a clear surface.
 */
export type IncidentStatus = 'open' | 'acknowledged' | 'review' | 'completed' | 'verify_review' | 'resolved'

/** Camera verification of a staff completion, derived at the playhead (never stored). */
export type Verification = 'not_completed' | 'pending' | 'verified' | 'review_required' | 'unavailable' | 'camera_only'

export type IncidentHistoryKind =
  | 'opened'
  | 'acknowledged'
  | 'still_in_use'
  | 'review_needed'
  | 'camera_lost'
  | 'camera_restored'
  | 'resolved'
  | 'completed'
  | 'verification_review'

export interface IncidentHistoryEntry {
  atMs: number
  kind: IncidentHistoryKind
  /** True for staff interactions that exist only in this browser. */
  local: boolean
  /** Unverified demo actor of a staff action. */
  actor?: string
}

export interface IncidentView {
  key: string
  runId: string
  cameraId: string
  incidentId: string
  tableId: string
  openedAtMs: number
  openedEventId: string
  /** duration_ms exactly as supplied on cleaning_opened. */
  reportedOpenDurationMs: number
  status: IncidentStatus
  acknowledgedAtMs: number | null
  /** Unverified demo actor who claimed the task (shared sessions). */
  acknowledgedBy: string | null
  reviewAtMs: number | null
  reviewSource: 'review_needed' | 'staff' | null
  resolvedAtMs: number | null
  /** duration_ms exactly as supplied on cleaning_resolved. */
  reportedResolvedDurationMs: number | null
  /** Table state is unknown right now (e.g. camera dropout). */
  cameraUnavailable: boolean
  /** Start of the occupied state that preceded the dirty state, if observed. */
  occupiedSinceMs: number | null
  /** Start of the dirty state covering the alert, if observed. */
  dirtySinceMs: number | null
  /** Staff "Mark as cleaned" (replay time), its unverified actor and grace period. */
  completedAtMs: number | null
  completedBy: string | null
  verificationGraceMs: number | null
  verification: Verification
  /** completedAtMs + grace; a review is raised when the camera has not confirmed by then. */
  verificationDueAtMs: number | null
  /** When a verification review became required (kept after a late camera confirmation). */
  reviewSinceMs: number | null
  history: IncidentHistoryEntry[]
  hasDiagnostics: boolean
}

export interface TableView {
  key: string
  runId: string
  cameraId: string
  tableId: string
  state: TableState
  /** Timestamp of the event that set the current state; null if never observed. */
  sinceMs: number | null
  reason: string | null
  openIncidentKey: string | null
  /** Time in a known state (occupied/clear/dirty) up to atMs. */
  observedMs: number
  occupiedMs: number
  dirtySinceMs: number | null
  /** Start of the latest occupied state (kept through the following dirty state). */
  lastOccupiedSinceMs: number | null
}

export interface Projection {
  atMs: number
  appliedCount: number
  tables: Map<string, TableView>
  incidents: IncidentView[]
  diagnostics: Diagnostic[]
}

interface TableAccumulator extends TableView {
  segmentStart: number | null
  /** False when the current dirty state began at the table's first observation. */
  dirtyStartObserved: boolean
}

function emptyTable(runId: string, cameraId: string, tableId: string): TableAccumulator {
  return {
    key: tableKey(runId, cameraId, tableId),
    runId,
    cameraId,
    tableId,
    state: 'unknown',
    sinceMs: null,
    reason: null,
    openIncidentKey: null,
    observedMs: 0,
    occupiedMs: 0,
    dirtySinceMs: null,
    lastOccupiedSinceMs: null,
    segmentStart: null,
    dirtyStartObserved: false,
  }
}

function closeSegment(table: TableAccumulator, untilMs: number): void {
  if (table.segmentStart === null) return
  const span = Math.max(0, untilMs - table.segmentStart)
  if (table.state !== 'unknown') table.observedMs += span
  if (table.state === 'occupied') table.occupiedMs += span
  table.segmentStart = untilMs
}

function fmtMs(ms: number): string {
  return `${ms.toLocaleString('en-US')} ms`
}

export function project(
  timeline: Timeline,
  atMs: number,
  actions: readonly StaffAction[] = [],
  knownTables: readonly { runId: string; cameraId: string; tableId: string }[] = [],
): Projection {
  const tables = new Map<string, TableAccumulator>()
  const incidents = new Map<string, MutableIncident>()
  const diagnostics: Diagnostic[] = [...timeline.diagnostics]

  for (const t of knownTables) {
    const table = emptyTable(t.runId, t.cameraId, t.tableId)
    tables.set(table.key, table)
  }
  const tableFor = (runId: string, cameraId: string, tableId: string): TableAccumulator => {
    const key = tableKey(runId, cameraId, tableId)
    let table = tables.get(key)
    if (!table) {
      table = emptyTable(runId, cameraId, tableId)
      tables.set(key, table)
    }
    return table
  }

  const applied = countAtOrBefore(timeline.events, atMs)
  for (let i = 0; i < applied; i += 1) {
    const event = timeline.events[i]!
    if (!isTableEvent(event)) continue
    const table = tableFor(event.run_id, event.camera_id, event.table_id)

    if (event.type === 'table_state') {
      closeSegment(table, event.ts_ms)
      const wasUnknown = table.state === 'unknown' && table.sinceMs !== null
      const firstObservation = table.sinceMs === null
      table.state = event.state
      table.sinceMs = event.ts_ms
      table.reason = event.reason ?? null
      table.segmentStart = event.ts_ms
      if (event.state === 'dirty') {
        table.dirtySinceMs = event.ts_ms
        table.dirtyStartObserved = !firstObservation
      }
      else if (event.state !== 'unknown') table.dirtySinceMs = null
      if (event.state === 'occupied') table.lastOccupiedSinceMs = event.ts_ms
      const open = table.openIncidentKey ? incidents.get(table.openIncidentKey) : undefined
      if (open) {
        if (event.state === 'unknown') open.history.push({ atMs: event.ts_ms, kind: 'camera_lost', local: false })
        else if (wasUnknown) open.history.push({ atMs: event.ts_ms, kind: 'camera_restored', local: false })
      }
      continue
    }

    const key = incidentKey(event.run_id, event.camera_id, event.incident_id)
    const existing = incidents.get(key)

    if (event.type === 'cleaning_opened') {
      if (existing) continue // same incident id opened twice: keep the first
      const incident = openIncident(event, key)
      incident.dirtySinceAtOpen = table.dirtySinceMs
      incident.dirtySinceMs = table.dirtyStartObserved ? table.dirtySinceMs : null
      incident.occupiedSinceMs =
        table.lastOccupiedSinceMs !== null && (table.dirtySinceMs === null || table.lastOccupiedSinceMs <= table.dirtySinceMs)
          ? table.lastOccupiedSinceMs
          : null
      if (table.dirtySinceMs !== null) {
        const observed = event.ts_ms - table.dirtySinceMs
        if (observed !== event.duration_ms) {
          incident.hasDiagnostics = true
          diagnostics.push({
            code: 'duration_mismatch',
            eventId: event.event_id,
            tsMs: event.ts_ms,
            message: `Table ${event.table_id}: cleaning_opened reports duration_ms ${fmtMs(event.duration_ms)}, but the dirty state began ${fmtMs(observed)} earlier. The original value is kept and not shown as a verified wait.`,
          })
        }
      }
      incidents.set(key, incident)
      table.openIncidentKey = key
      continue
    }

    if (!existing) {
      diagnostics.push({
        code: 'resolution_without_open',
        eventId: event.event_id,
        tsMs: event.ts_ms,
        message: `${event.type} for incident ${event.incident_id} arrived without a matching cleaning_opened.`,
      })
      continue
    }
    if (existing.tableId !== event.table_id) {
      diagnostics.push({
        code: 'table_mismatch',
        eventId: event.event_id,
        tsMs: event.ts_ms,
        message: `${event.type} for incident ${event.incident_id} names table ${event.table_id}, but the incident opened on ${existing.tableId}.`,
      })
      existing.hasDiagnostics = true
    }
    if (existing.resolvedAtMs !== null) {
      diagnostics.push({
        code: 'event_after_resolution',
        eventId: event.event_id,
        tsMs: event.ts_ms,
        message: `${event.type} for incident ${event.incident_id} arrived after it was resolved.`,
      })
      continue
    }

    if (event.type === 'review_needed') {
      existing.reviewAtMs = event.ts_ms
      existing.reviewSource = 'review_needed'
      existing.history.push({ atMs: event.ts_ms, kind: 'review_needed', local: false })
      continue
    }

    // cleaning_resolved
    existing.resolvedAtMs = event.ts_ms
    existing.reportedResolvedDurationMs = event.duration_ms
    existing.history.push({ atMs: event.ts_ms, kind: 'resolved', local: false })
    const dirtyStart = existing.dirtySinceAtOpen
    const sinceDirty = dirtyStart === null ? null : event.ts_ms - dirtyStart
    const sinceOpen = event.ts_ms - existing.openedAtMs
    if (event.duration_ms !== sinceOpen && event.duration_ms !== sinceDirty) {
      existing.hasDiagnostics = true
      diagnostics.push({
        code: 'duration_mismatch',
        eventId: event.event_id,
        tsMs: event.ts_ms,
        message: `Table ${event.table_id}: cleaning_resolved reports duration_ms ${fmtMs(event.duration_ms)}; the timeline shows ${fmtMs(sinceOpen)} since the alert${sinceDirty === null ? '' : ` and ${fmtMs(sinceDirty)} since the dirty state`}. The original value is kept.`,
      })
    }
    const owner = tables.get(tableKey(existing.runId, existing.cameraId, existing.tableId))
    if (owner && owner.openIncidentKey === key) owner.openIncidentKey = null
  }

  for (const table of tables.values()) closeSegment(table, atMs)

  // Staff actions live on the same timeline: only those at or before atMs,
  // within the incident's open interval, count.
  const ordered = [...actions].sort((a, b) => a.atMs - b.atMs || a.seq - b.seq)
  for (const action of ordered) {
    if (action.atMs > atMs) continue
    const incident = incidents.get(action.incidentKey)
    if (!incident || action.atMs < incident.openedAtMs) continue
    if (incident.resolvedAtMs !== null && action.atMs >= incident.resolvedAtMs) continue
    if (incident.completedAtMs !== null) continue // a completion is final for staff actions
    if (action.kind === 'acknowledge') {
      if (incident.acknowledgedAtMs !== null) continue // one claim per incident
      incident.acknowledgedAtMs = action.atMs
      incident.acknowledgedBy = action.actor ?? null
      if (incident.reviewSource === 'staff') {
        incident.reviewSource = null
        incident.reviewAtMs = null
      }
    } else if (action.kind === 'staff_completed') {
      // Only an assigned task can be marked cleaned (the API also checks the actor).
      if (incident.acknowledgedAtMs === null) continue
      incident.completedAtMs = action.atMs
      incident.completedBy = action.actor ?? incident.acknowledgedBy
      incident.verificationGraceMs = action.graceMs ?? DEFAULT_VERIFICATION_GRACE_MS
    } else if (incident.reviewSource !== 'review_needed') {
      incident.reviewSource = 'staff'
      incident.reviewAtMs = action.atMs
    }
    incident.history.push({
      atMs: action.atMs,
      kind: action.kind === 'acknowledge' ? 'acknowledged' : action.kind === 'staff_completed' ? 'completed' : 'still_in_use',
      local: !action.shared,
      actor: action.actor,
    })
  }

  const views: IncidentView[] = []
  for (const incident of incidents.values()) {
    const owner = tables.get(tableKey(incident.runId, incident.cameraId, incident.tableId))
    incident.cameraUnavailable = incident.resolvedAtMs === null && owner?.state === 'unknown'
    const cameraState = owner && owner.sinceMs !== null ? owner.state : null
    const v = verificationAt(incident, cameraState, atMs)
    incident.verification = v.verification
    incident.verificationDueAtMs = v.dueAtMs
    incident.reviewSinceMs = v.reviewSinceMs
    if (v.reviewSinceMs !== null && v.reviewSinceMs <= atMs) {
      incident.history.push({ atMs: v.reviewSinceMs, kind: 'verification_review', local: false })
    }
    incident.status =
      incident.resolvedAtMs !== null
        ? 'resolved'
        : v.verification === 'review_required'
          ? 'verify_review'
          : incident.completedAtMs !== null
            ? 'completed'
            : incident.reviewSource !== null
              ? 'review'
              : incident.acknowledgedAtMs !== null
                ? 'acknowledged'
                : 'open'
    incident.history.sort((a, b) => a.atMs - b.atMs)
    const { dirtySinceAtOpen: _unused, ...view } = incident
    void _unused
    views.push(view)
  }
  views.sort((a, b) => a.openedAtMs - b.openedAtMs || (a.incidentId < b.incidentId ? -1 : 1))

  const tableViews = new Map<string, TableView>()
  for (const [key, { segmentStart: _s, dirtyStartObserved: _d, ...view }] of tables) {
    void _s
    void _d
    tableViews.set(key, view)
  }
  return { atMs, appliedCount: applied, tables: tableViews, incidents: views, diagnostics }
}

interface MutableIncident extends IncidentView {
  dirtySinceAtOpen: number | null
}

/**
 * Camera verification of a staff completion at `atMs` (same rules as the backend's
 * domain.cleaning_workflow): camera confirmation wins; an unseen table makes verification
 * unavailable without raising a review; otherwise a review is due after the grace period.
 */
export function verificationAt(
  incident: Pick<IncidentView, 'completedAtMs' | 'verificationGraceMs' | 'resolvedAtMs'>,
  cameraState: TableState | null,
  atMs: number,
): { verification: Verification; dueAtMs: number | null; reviewSinceMs: number | null } {
  const { completedAtMs, resolvedAtMs } = incident
  if (completedAtMs === null) {
    return { verification: resolvedAtMs !== null ? 'camera_only' : 'not_completed', dueAtMs: null, reviewSinceMs: null }
  }
  const due = completedAtMs + (incident.verificationGraceMs ?? DEFAULT_VERIFICATION_GRACE_MS)
  if (resolvedAtMs !== null) return { verification: 'verified', dueAtMs: due, reviewSinceMs: resolvedAtMs > due ? due : null }
  if (cameraState === null || cameraState === 'unknown') return { verification: 'unavailable', dueAtMs: due, reviewSinceMs: null }
  // A table the camera already sees as clear waits for the pipeline's confirmation; no review.
  if (atMs < due || cameraState === 'clear') return { verification: 'pending', dueAtMs: due, reviewSinceMs: null }
  return { verification: 'review_required', dueAtMs: due, reviewSinceMs: due }
}

function openIncident(event: CleaningOpenedEvent, key: string): MutableIncident {
  return {
    key,
    runId: event.run_id,
    cameraId: event.camera_id,
    incidentId: event.incident_id,
    tableId: event.table_id,
    openedAtMs: event.ts_ms,
    openedEventId: event.event_id,
    reportedOpenDurationMs: event.duration_ms,
    status: 'open',
    acknowledgedAtMs: null,
    acknowledgedBy: null,
    reviewAtMs: null,
    reviewSource: null,
    resolvedAtMs: null,
    reportedResolvedDurationMs: null,
    cameraUnavailable: false,
    occupiedSinceMs: null,
    dirtySinceMs: null,
    completedAtMs: null,
    completedBy: null,
    verificationGraceMs: null,
    verification: 'not_completed',
    verificationDueAtMs: null,
    reviewSinceMs: null,
    history: [{ atMs: event.ts_ms, kind: 'opened', local: false }],
    hasDiagnostics: false,
    dirtySinceAtOpen: null,
  }
}

/**
 * Active queue order: oldest unclaimed first, then camera reviews after a completion, then
 * assigned, then "still in use" reviews, then completed tasks waiting for the camera.
 */
export function activeQueue(incidents: readonly IncidentView[]): IncidentView[] {
  const rank: Record<IncidentStatus, number> = { open: 0, verify_review: 1, acknowledged: 2, review: 3, completed: 4, resolved: 5 }
  return incidents
    .filter((i) => i.status !== 'resolved')
    .sort((a, b) => rank[a.status] - rank[b.status] || a.openedAtMs - b.openedAtMs)
}

export function resolvedHistory(incidents: readonly IncidentView[]): IncidentView[] {
  return incidents
    .filter((i) => i.status === 'resolved')
    .sort((a, b) => (b.resolvedAtMs ?? 0) - (a.resolvedAtMs ?? 0))
}
