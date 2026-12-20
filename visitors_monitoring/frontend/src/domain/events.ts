/**
 * Event contract (schema 1.0, table producer contract 1.1) as consumed by the frontend.
 * Mirrors visitors_monitoring/docs/event_contracts.md. Producer values are kept
 * exactly as received; nothing here derives, re-times or re-identifies events.
 */

export type TableState = 'occupied' | 'clear' | 'dirty' | 'unknown'
export const TABLE_STATES: readonly TableState[] = ['occupied', 'clear', 'dirty', 'unknown']

export type EventSource = 'visitor_pipeline' | 'table_pipeline' | 'analytics'

interface EventBase {
  schema_version: string
  event_id: string
  run_id: string
  camera_id: string
  ts_ms: number
  source: EventSource
  confidence?: number
}

interface TableEventBase extends EventBase {
  table_id: string
  reason?: string
  snapshot_path?: string
  /** Set by the importer when an explicit camera alias mapped a legacy producer id (e.g. cam_g421). */
  producer_camera_id?: string
  /** Set by the importer's verified pre-1.1 timeline correction: the producer's original ts_ms. */
  producer_ts_ms?: number
}

export interface TableStateEvent extends TableEventBase {
  type: 'table_state'
  state: TableState
  prev_state?: TableState
  /** Contract 1.1, dirty after a departure: when the guests were last seen. */
  departure_ms?: number
  /** Contract 1.1, occupied: start of the seated presence that confirmed it. */
  arrival_ms?: number
}

interface CleaningEventBase extends TableEventBase {
  incident_id: string
  /** Contract 1.1: the producer's incident start (guest departure). */
  dirty_since_ms?: number
}

/** duration_ms: observed dirty time (camera dropouts excluded) when the alert opened. */
export interface CleaningOpenedEvent extends CleaningEventBase {
  type: 'cleaning_opened'
  duration_ms: number
}

/**
 * Camera-verified clearance. ts_ms is the confirmation; clear_since_ms (1.1) is when the
 * clear surface was first seen; duration_ms = clear_since_ms - dirty_since_ms.
 * A legacy event with a reason in DISMISSAL_REASONS is a dismissal, not a clearance.
 */
export interface CleaningResolvedEvent extends CleaningEventBase {
  type: 'cleaning_resolved'
  duration_ms: number
  clear_since_ms?: number
}

/** Guests sat down before the table was cleared; the incident ends here. */
export interface ReviewNeededEvent extends CleaningEventBase {
  type: 'review_needed'
  duration_ms?: number
}

/** Contract 1.1: dirty monitoring was switched off; the incident ends without a cleaning. */
export interface CleaningDismissedEvent extends CleaningEventBase {
  type: 'cleaning_dismissed'
  duration_ms: number
}

/** Reasons meaning "dirty monitoring was switched off", never "the table was cleaned". */
export const DISMISSAL_REASONS: readonly string[] = ['dirty_monitoring_disabled', 'dirty_disabled_by_system']

/** The producer's sustained-clearance rule: the only camera confirmation of a clear table. */
export const CONFIRMED_CLEARANCE_REASON = 'sustained_clear_verified'

/** A dismissal in either form: cleaning_dismissed, or a pre-1.1 cleaning_resolved with a dismissal reason. */
export function isDismissal(event: OperationalEvent): boolean {
  if (event.type === 'cleaning_dismissed') return true
  return event.type === 'cleaning_resolved' && DISMISSAL_REASONS.includes(event.reason ?? '')
}

export type VisitorEventType = 'entered' | 'exited' | 'cashier_visited' | 'track_lost'
export const VISITOR_EVENT_TYPES: readonly VisitorEventType[] = [
  'entered',
  'exited',
  'cashier_visited',
  'track_lost',
]

export interface VisitorEvent extends EventBase {
  type: VisitorEventType
  track_id: string
  zone_id?: string
}

export interface PotentialLocationIssueEvent extends EventBase {
  type: 'potential_location_issue'
  table_id: string
  opportunity_count: number
  selection_count: number
  reason?: string
}

export type TableEvent =
  | TableStateEvent
  | CleaningOpenedEvent
  | CleaningResolvedEvent
  | ReviewNeededEvent
  | CleaningDismissedEvent

export type OperationalEvent = TableEvent | VisitorEvent | PotentialLocationIssueEvent
export type EventType = OperationalEvent['type']

export const TABLE_EVENT_TYPES = [
  'table_state',
  'cleaning_opened',
  'cleaning_resolved',
  'review_needed',
  'cleaning_dismissed',
] as const

export function isTableEvent(event: OperationalEvent): event is TableEvent {
  return (TABLE_EVENT_TYPES as readonly string[]).includes(event.type)
}

export function isVisitorEvent(event: OperationalEvent): event is VisitorEvent {
  return (VISITOR_EVENT_TYPES as readonly string[]).includes(event.type)
}

/** Stable identity of an incident: run, camera and producer incident id. */
export function incidentKey(runId: string, cameraId: string, incidentId: string): string {
  return `${runId}\u0000${cameraId}\u0000${incidentId}`
}

/** Stable identity of a table within a run and camera. */
export function tableKey(runId: string, cameraId: string, tableId: string): string {
  return `${runId}\u0000${cameraId}\u0000${tableId}`
}
