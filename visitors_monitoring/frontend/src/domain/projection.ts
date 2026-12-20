/**
 * Event projection: the single source of truth for every screen.
 *
 * `project(timeline, atMs, actions)` applies every event with ts_ms <= atMs in
 * (ts_ms, event_id) order and returns table and incident views. It is a pure
 * function, so seeking backward, restarting or switching views can never leave
 * stale state behind. It does not re-implement the CV state machine: incidents
 * open and end only on producer cleaning events (contract 1.1), exactly like the
 * backend's domain.analytics.replay:
 *   cleaning_resolved  -> resolved   (reason sustained_clear_verified only: the only "cleared")
 *                      -> unconfirmed (any other reason: ended, not a camera confirmation)
 *   cleaning_dismissed -> dismissed  (dirty monitoring switched off; also a pre-1.1
 *                                     cleaning_resolved with a dismissal reason)
 *   review_needed      -> reoccupied (guests sat down before clearing; ends the task)
 *
 * Stage 8B.1 (MVP, default): the employee's "Mark as cleaned" closes the task
 * (`completed`). Camera outcomes after it are kept as camera notes and never reopen or
 * overwrite it; camera outcomes before it still end the request. Camera verification of a
 * completion (`awaiting_verification`, `verify_review`) is only used with
 * `cameraVerification: true`. An alert that repeats a dirty episode already marked cleaned
 * (no occupancy since the completion) is `repeat`, never a new task.
 */
import {
  CONFIRMED_CLEARANCE_REASON,
  DISMISSAL_REASONS,
  incidentKey,
  isDismissal,
  isTableEvent,
  tableKey,
  type CleaningOpenedEvent,
  type TableState,
} from './events'
import { countAtOrBefore, type Diagnostic, type Timeline } from './timeline'

export type StaffActionKind = 'acknowledge' | 'still_in_use' | 'staff_completed'

/** Default camera grace period after "Mark as cleaned" for browser-local replays (the API stores its own). */
export const DEFAULT_VERIFICATION_GRACE_MS = 30_000

/**
 * Camera verification after "Mark as cleaned" for browser-local replays. Off by default
 * (Stage 8B.1 MVP); a shared API session uses the API's own `camera_verification_enabled`.
 */
export const LOCAL_CAMERA_VERIFICATION: boolean = (import.meta.env?.VITE_CAMERA_VERIFICATION as string | undefined) === 'true'

export interface ProjectOptions {
  /** True: Stage 7/8B camera verification after a completion. False (default): the completion closes the task. */
  cameraVerification?: boolean
}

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
 * Active: open (needs cleaning, nobody assigned) · acknowledged (in progress) · review (staff
 * said "Still in use") · and, with camera verification on only: awaiting_verification (marked
 * cleaned, waiting for the camera, or the camera cannot see the table) · verify_review (marked
 * cleaned but the camera still reports it not clear after the grace period).
 * Ended: completed (MVP: an employee marked it cleaned) · repeat (an alert for a visit already
 * marked cleaned) · resolved (the camera confirmed a clear table) · reoccupied (guests sat down
 * before clearing; needs review) · dismissed (dirty monitoring switched off; nothing was cleaned)
 * · unconfirmed (closed without a confirmed clear surface; needs review).
 */
export type IncidentStatus =
  | 'open'
  | 'acknowledged'
  | 'review'
  | 'awaiting_verification'
  | 'verify_review'
  | 'completed'
  | 'repeat'
  | 'resolved'
  | 'reoccupied'
  | 'dismissed'
  | 'unconfirmed'

export const ENDED_STATUSES: readonly IncidentStatus[] = ['completed', 'repeat', 'resolved', 'reoccupied', 'dismissed', 'unconfirmed']

/** The incident has an outcome: staff can no longer act on it. */
export function isEnded(status: IncidentStatus): boolean {
  return ENDED_STATUSES.includes(status)
}

/** Camera verification of a staff completion, derived at the playhead (never stored). */
export type Verification =
  | 'not_completed'
  | 'pending'
  | 'verified'
  | 'review_required'
  | 'unavailable'
  | 'camera_only'
  | 'monitoring_disabled'
  | 'reoccupied'
  | 'not_confirmed'
  | 'not_required'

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
  | 'dismissed'
  | 'unconfirmed'
  | 'camera_note'

export interface IncidentHistoryEntry {
  atMs: number
  kind: IncidentHistoryKind
  /** True for staff interactions that exist only in this browser. */
  local: boolean
  /** Unverified demo actor of a staff action. */
  actor?: string
  /** camera_note: what the camera reported after the task was closed by staff. */
  note?: string
}

/** The earlier staff completion a repeat alert belongs to (same table, same visit). */
export interface RepeatRef {
  incidentId: string
  completedAtMs: number
  completedBy: string | null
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
  /** Camera-verified clearance (cleaning_resolved) only; never a dismissal. */
  resolvedAtMs: number | null
  /** duration_ms exactly as supplied on cleaning_resolved. */
  reportedResolvedDurationMs: number | null
  /** Dirty monitoring switched off (cleaning_dismissed or a pre-1.1 dismissal). */
  dismissedAtMs: number | null
  dismissalReason: string | null
  /** When the incident ended: resolution, dismissal or review_needed. */
  endedAtMs: number | null
  /** Contract 1.1: when the guests were last seen (producer departure_ms). */
  departureMs: number | null
  /** Contract 1.1: when those guests sat down (producer arrival_ms on the occupied state). */
  arrivalMs: number | null
  /** Closed by a cleaning_resolved without the sustained_clear_verified reason. */
  unconfirmedAtMs: number | null
  /** departure - arrival (producer instants only). */
  occupancyMs: number | null
  /** departure - first clear frame (camera-verified only). */
  dirtyDurationMs: number | null
  /** departure - camera confirmation: guests leave until the table is ready (verified only). */
  turnaroundMs: number | null
  /** Contract 1.1: the producer's incident start (dirty_since_ms). */
  producerDirtySinceMs: number | null
  /** Contract 1.1: when the camera first saw the sustained clear surface it confirmed. */
  clearSinceMs: number | null
  /** Time the camera could not see the table between dirty classification and the end (or atMs). */
  unobservedMs: number
  /** Table state is unknown right now (e.g. camera dropout). */
  cameraUnavailable: boolean
  /** Start of the occupied state that preceded the dirty state, if observed. */
  occupiedSinceMs: number | null
  /** Dirty classification: start of the dirty episode covering the alert, if observed. */
  dirtySinceMs: number | null
  /** Staff "Mark as cleaned" (replay time), its unverified actor and grace period. */
  completedAtMs: number | null
  completedBy: string | null
  verificationGraceMs: number | null
  verification: Verification
  /** Whether this projection used camera verification after a completion. */
  cameraVerification: boolean
  /** When the task closed for staff: completion (MVP), camera outcome, or the repeat alert's arrival. */
  closedAtMs: number | null
  /** Set when this alert repeats a visit already marked cleaned. */
  repeatOf: RepeatRef | null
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
  /** When the producer reported dirty monitoring switched off for this table, if it did. */
  monitoringDisabledAtMs: number | null
  /** arrival_ms of the latest occupied state (kept through the following dirty state). */
  lastArrivalMs: number | null
}

export interface Projection {
  atMs: number
  appliedCount: number
  tables: Map<string, TableView>
  incidents: IncidentView[]
  diagnostics: Diagnostic[]
}

interface TableAccumulator extends TableView {
  /** (ts, state) of every camera state change up to atMs (repeat-alert detection). */
  transitions: [number, TableState][]
  segmentStart: number | null
  /** False when the dirty episode began at the first observation or after a dropout. */
  dirtyStartObserved: boolean
  /** departure_ms of the dirty episode's first dirty event (contract 1.1). */
  dirtyDepartureMs: number | null
  /** Unknown time inside the current dirty episode, before any alert. */
  dirtyUnobservedMs: number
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
    monitoringDisabledAtMs: null,
    lastArrivalMs: null,
    transitions: [],
    segmentStart: null,
    dirtyStartObserved: false,
    dirtyDepartureMs: null,
    dirtyUnobservedMs: 0,
  }
}

function closeSegment(table: TableAccumulator, untilMs: number, open: MutableIncident | undefined): void {
  if (table.segmentStart === null) return
  const span = Math.max(0, untilMs - table.segmentStart)
  if (table.state !== 'unknown') table.observedMs += span
  if (table.state === 'occupied') table.occupiedMs += span
  if (table.state === 'unknown') {
    if (open) open.unobservedMs += span
    else if (table.dirtySinceMs !== null) table.dirtyUnobservedMs += span
  }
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
  options: ProjectOptions = {},
): Projection {
  const cameraVerification = options.cameraVerification ?? false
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
  const openOf = (table: TableAccumulator) => (table.openIncidentKey ? incidents.get(table.openIncidentKey) : undefined)
  for (let i = 0; i < applied; i += 1) {
    const event = timeline.events[i]!
    if (!isTableEvent(event)) continue
    const table = tableFor(event.run_id, event.camera_id, event.table_id)

    if (event.type === 'table_state') {
      const open = openOf(table)
      closeSegment(table, event.ts_ms, open)
      const previous = table.sinceMs === null ? null : table.state
      const wasUnknown = previous === 'unknown'
      table.state = event.state
      table.transitions.push([event.ts_ms, event.state])
      table.sinceMs = event.ts_ms
      table.reason = event.reason ?? null
      table.segmentStart = event.ts_ms
      if (event.state === 'dirty') {
        // A dropout inside a dirty episode does not restart it (same rule as the backend).
        if (table.dirtySinceMs === null) {
          table.dirtySinceMs = event.ts_ms
          table.dirtyStartObserved = previous !== null && previous !== 'unknown'
          table.dirtyDepartureMs = event.departure_ms ?? null
          table.dirtyUnobservedMs = 0
        }
      } else if (event.state !== 'unknown') {
        table.dirtySinceMs = null
        table.dirtyDepartureMs = null
        table.dirtyUnobservedMs = 0
      }
      if (event.state === 'occupied') {
        table.lastOccupiedSinceMs = event.ts_ms
        table.lastArrivalMs = event.arrival_ms ?? null
      }
      if (DISMISSAL_REASONS.includes(event.reason ?? '')) table.monitoringDisabledAtMs = event.ts_ms
      if (open) {
        if (event.state === 'unknown') open.history.push({ atMs: event.ts_ms, kind: 'camera_lost', local: false })
        else if (wasUnknown) open.history.push({ atMs: event.ts_ms, kind: 'camera_restored', local: false })
      }
      continue
    }

    const key = incidentKey(event.run_id, event.camera_id, event.incident_id)
    const existing = incidents.get(key)

    if (event.type === 'cleaning_opened') {
      if (existing) {
        diagnostics.push({
          code: 'repeated_opening',
          eventId: event.event_id,
          tsMs: event.ts_ms,
          message: `Incident ${event.incident_id} was opened again; the first alert is kept (one alert per incident).`,
        })
        continue
      }
      const incident = openIncident(event, key)
      incident.dirtySinceAtOpen = table.dirtySinceMs
      incident.dirtySinceMs = table.dirtyStartObserved ? table.dirtySinceMs : null
      incident.departureMs = table.dirtyDepartureMs
      incident.arrivalMs = table.dirtyDepartureMs !== null ? table.lastArrivalMs : null
      incident.unobservedMs = table.dirtyUnobservedMs
      incident.occupiedSinceMs =
        table.lastOccupiedSinceMs !== null && (table.dirtySinceMs === null || table.lastOccupiedSinceMs <= table.dirtySinceMs)
          ? table.lastOccupiedSinceMs
          : null
      // Producer durations keep their own meaning (observed dirty time since the departure);
      // they are only checked against the producer's own instants (contract 1.1).
      if (event.dirty_since_ms !== undefined && event.duration_ms > event.ts_ms - event.dirty_since_ms) {
        incident.hasDiagnostics = true
        diagnostics.push({
          code: 'producer_duration_inconsistent',
          eventId: event.event_id,
          tsMs: event.ts_ms,
          message: `Table ${event.table_id}: cleaning_opened reports ${fmtMs(event.duration_ms)} of observed dirty time, more than the ${fmtMs(event.ts_ms - event.dirty_since_ms)} since its dirty_since_ms. The original value is kept.`,
        })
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
    if (existing.endedAtMs !== null) {
      diagnostics.push({
        code: 'event_after_end',
        eventId: event.event_id,
        tsMs: event.ts_ms,
        message: `${event.type} for incident ${event.incident_id} arrived after it had ended; the first outcome is kept.`,
      })
      continue
    }

    existing.endedAtMs = event.ts_ms
    existing.producerDirtySinceMs = event.dirty_since_ms ?? existing.producerDirtySinceMs
    const owner = tables.get(tableKey(existing.runId, existing.cameraId, existing.tableId))
    if (owner && owner.openIncidentKey === key) owner.openIncidentKey = null

    if (isDismissal(event)) {
      existing.dismissedAtMs = event.ts_ms
      existing.dismissalReason = event.reason ?? null
      existing.history.push({ atMs: event.ts_ms, kind: 'dismissed', local: false })
      if (owner) owner.monitoringDisabledAtMs = event.ts_ms
      continue
    }
    if (event.type === 'review_needed') {
      existing.reviewAtMs = event.ts_ms
      existing.reviewSource = 'review_needed'
      existing.history.push({ atMs: event.ts_ms, kind: 'review_needed', local: false })
      continue
    }
    if (event.type !== 'cleaning_resolved') continue
    if (event.reason !== CONFIRMED_CLEARANCE_REASON) {
      // Closed without the producer's sustained-clearance rule: never a camera confirmation.
      existing.unconfirmedAtMs = event.ts_ms
      existing.history.push({ atMs: event.ts_ms, kind: 'unconfirmed', local: false })
      continue
    }

    existing.resolvedAtMs = event.ts_ms
    existing.reportedResolvedDurationMs = event.duration_ms
    existing.clearSinceMs = event.clear_since_ms ?? null
    existing.history.push({ atMs: event.ts_ms, kind: 'resolved', local: false })
    if (
      event.clear_since_ms !== undefined &&
      event.dirty_since_ms !== undefined &&
      event.duration_ms !== event.clear_since_ms - event.dirty_since_ms
    ) {
      existing.hasDiagnostics = true
      diagnostics.push({
        code: 'producer_duration_inconsistent',
        eventId: event.event_id,
        tsMs: event.ts_ms,
        message: `Table ${event.table_id}: cleaning_resolved reports duration_ms ${fmtMs(event.duration_ms)}, but clear_since_ms - dirty_since_ms is ${fmtMs(event.clear_since_ms - event.dirty_since_ms)}. The original value is kept.`,
      })
    }
  }

  for (const table of tables.values()) closeSegment(table, atMs, openOf(table))

  // An alert that repeats a visit already marked cleaned: the latest completion on the same
  // table at or before its opening, with no occupancy since (same rule as the backend).
  const repeatOf = (incident: MutableIncident): RepeatRef | null => {
    let latest: MutableIncident | null = null
    for (const other of incidents.values()) {
      if (other.key === incident.key || other.completedAtMs === null || other.completedAtMs > incident.openedAtMs) continue
      if (other.runId !== incident.runId || other.cameraId !== incident.cameraId || other.tableId !== incident.tableId) continue
      if (latest === null || other.completedAtMs > (latest.completedAtMs ?? -1)) latest = other
    }
    if (latest === null || latest.completedAtMs === null) return null
    const done = latest.completedAtMs
    const history = tables.get(tableKey(incident.runId, incident.cameraId, incident.tableId))?.transitions ?? []
    let stateAtDone: TableState | null = null
    for (const [ts, state] of history) {
      if (ts > done) break
      stateAtDone = state
    }
    if (stateAtDone === 'occupied') return null
    if (history.some(([ts, state]) => ts > done && ts <= incident.openedAtMs && state === 'occupied')) return null
    return { incidentId: latest.incidentId, completedAtMs: done, completedBy: latest.completedBy }
  }

  // Staff actions live on the same timeline: only those at or before atMs,
  // within the incident's open interval, count.
  const ordered = [...actions].sort((a, b) => a.atMs - b.atMs || a.seq - b.seq)
  for (const action of ordered) {
    if (action.atMs > atMs) continue
    const incident = incidents.get(action.incidentKey)
    if (!incident || action.atMs < incident.openedAtMs) continue
    // A repeat alert is not a task: nothing applies to it (the API refuses it too).
    if (repeatOf(incident) !== null) continue
    // Nothing happens to an ended incident (resolved, reoccupied or dismissed).
    if (incident.endedAtMs !== null && action.atMs >= incident.endedAtMs) continue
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
    } else {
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
    incident.repeatOf = repeatOf(incident)
    incident.cameraVerification = cameraVerification
    const cameraState = owner && owner.sinceMs !== null ? owner.state : null
    const v = verificationAt(incident, cameraState, atMs, cameraVerification)
    incident.verification = v.verification
    incident.verificationDueAtMs = v.dueAtMs
    incident.reviewSinceMs = v.reviewSinceMs
    if (v.reviewSinceMs !== null && v.reviewSinceMs <= atMs) {
      incident.history.push({ atMs: v.reviewSinceMs, kind: 'verification_review', local: false })
    }
    const closedByStaff = !cameraVerification && incident.completedAtMs !== null
    incident.status =
      incident.repeatOf !== null
        ? 'repeat'
        : closedByStaff
          ? 'completed'
          : incident.resolvedAtMs !== null
        ? 'resolved'
        : incident.dismissedAtMs !== null
          ? 'dismissed'
          : incident.unconfirmedAtMs !== null
            ? 'unconfirmed'
          : incident.reviewSource === 'review_needed' && incident.endedAtMs !== null
            ? 'reoccupied'
            : v.verification === 'review_required'
          ? 'verify_review'
          : incident.completedAtMs !== null
            ? 'awaiting_verification'
            : incident.reviewSource !== null
              ? 'review'
              : incident.acknowledgedAtMs !== null
                ? 'acknowledged'
                : 'open'
    incident.closedAtMs =
      incident.status === 'repeat' ? incident.openedAtMs : closedByStaff ? incident.completedAtMs : incident.endedAtMs
    incident.cameraUnavailable = !isEnded(incident.status) && owner?.state === 'unknown'
    if (closedByStaff && incident.completedAtMs !== null) {
      // Camera outcomes after the completion are camera facts, not task outcomes.
      const done = incident.completedAtMs
      incident.history = incident.history.map((h) => (h.atMs >= done && !h.local && CAMERA_OUTCOME_NOTE[h.kind] ? { ...h, kind: 'camera_note', note: CAMERA_OUTCOME_NOTE[h.kind] } : h))
    }
    const dep = incident.departureMs
    incident.occupancyMs = dep !== null && incident.arrivalMs !== null ? dep - incident.arrivalMs : null
    incident.dirtyDurationMs = dep !== null && incident.clearSinceMs !== null && incident.resolvedAtMs !== null ? incident.clearSinceMs - dep : null
    incident.turnaroundMs = dep !== null && incident.resolvedAtMs !== null ? incident.resolvedAtMs - dep : null
    incident.history.sort((a, b) => a.atMs - b.atMs)
    const { dirtySinceAtOpen: _unused, ...view } = incident
    void _unused
    views.push(view)
  }
  views.sort((a, b) => a.openedAtMs - b.openedAtMs || (a.incidentId < b.incidentId ? -1 : 1))

  const tableViews = new Map<string, TableView>()
  for (const [key, { segmentStart: _s, dirtyStartObserved: _d, dirtyDepartureMs: _p, dirtyUnobservedMs: _u, transitions: _t, ...view }] of tables) {
    void _t
    void _s
    void _d
    void _p
    void _u
    tableViews.set(key, view)
  }
  return { atMs, appliedCount: applied, tables: tableViews, incidents: views, diagnostics }
}

interface MutableIncident extends IncidentView {
  dirtySinceAtOpen: number | null
}

/** How a camera outcome reads once staff had already closed the task (MVP). */
const CAMERA_OUTCOME_NOTE: Partial<Record<IncidentHistoryKind, string>> = {
  resolved: 'Camera later saw the table clear (not needed to close the task)',
  review_needed: 'Camera later saw guests at the table',
  dismissed: 'Dirty monitoring was later switched off for this table',
  unconfirmed: 'The camera pipeline later closed its own request',
  verification_review: 'Camera still saw the table uncleared',
}

/**
 * Camera verification of a staff completion at `atMs` (same rules as the backend's
 * domain.cleaning_workflow): camera confirmation wins; an unseen table makes verification
 * unavailable without raising a review; otherwise a review is due after the grace period.
 */
export function verificationAt(
  incident: Pick<IncidentView, 'completedAtMs' | 'verificationGraceMs' | 'resolvedAtMs'> &
    Partial<Pick<IncidentView, 'dismissedAtMs' | 'reviewSource' | 'endedAtMs' | 'unconfirmedAtMs'>>,
  cameraState: TableState | null,
  atMs: number,
  cameraVerification = true,
): { verification: Verification; dueAtMs: number | null; reviewSinceMs: number | null } {
  const { completedAtMs, resolvedAtMs } = incident
  // MVP: the staff completion closes the task; the camera is not asked to verify it.
  if (!cameraVerification && completedAtMs !== null) return { verification: 'not_required', dueAtMs: null, reviewSinceMs: null }
  // Only sustained visible clearance verifies; a dismissal or a reoccupation never does.
  if (resolvedAtMs === null && incident.endedAtMs != null) {
    const due = completedAtMs === null ? null : completedAtMs + (incident.verificationGraceMs ?? DEFAULT_VERIFICATION_GRACE_MS)
    const ended: Verification =
      incident.dismissedAtMs != null ? 'monitoring_disabled' : incident.unconfirmedAtMs != null ? 'not_confirmed' : 'reoccupied'
    return { verification: ended, dueAtMs: due, reviewSinceMs: null }
  }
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
    dismissedAtMs: null,
    dismissalReason: null,
    endedAtMs: null,
    departureMs: null,
    arrivalMs: null,
    unconfirmedAtMs: null,
    occupancyMs: null,
    dirtyDurationMs: null,
    turnaroundMs: null,
    producerDirtySinceMs: event.dirty_since_ms ?? null,
    clearSinceMs: null,
    unobservedMs: 0,
    cameraUnavailable: false,
    occupiedSinceMs: null,
    dirtySinceMs: null,
    completedAtMs: null,
    completedBy: null,
    verificationGraceMs: null,
    verification: 'not_completed',
    cameraVerification: false,
    closedAtMs: null,
    repeatOf: null,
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
 * Ended incidents (cleared, needs review after reoccupation, monitoring disabled) are not here.
 */
export function activeQueue(incidents: readonly IncidentView[]): IncidentView[] {
  const rank: Record<IncidentStatus, number> = {
    open: 0,
    verify_review: 1,
    acknowledged: 2,
    review: 3,
    awaiting_verification: 4,
    completed: 5,
    repeat: 5,
    resolved: 5,
    reoccupied: 5,
    dismissed: 5,
    unconfirmed: 5,
  }
  return incidents
    .filter((i) => !isEnded(i.status))
    .sort((a, b) => rank[a.status] - rank[b.status] || a.openedAtMs - b.openedAtMs)
}

/** Closed tasks, latest first: completed, repeat alerts, cleared, reviews and monitoring disabled. */
export function resolvedHistory(incidents: readonly IncidentView[]): IncidentView[] {
  return incidents
    .filter((i) => isEnded(i.status))
    .sort((a, b) => (b.closedAtMs ?? b.endedAtMs ?? 0) - (a.closedAtMs ?? a.endedAtMs ?? 0))
}
