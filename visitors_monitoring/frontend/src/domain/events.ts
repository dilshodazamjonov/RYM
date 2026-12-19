/**
 * Event contract (schema 1.0) as consumed by the frontend.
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

export interface TableStateEvent extends EventBase {
  type: 'table_state'
  table_id: string
  state: TableState
  prev_state?: TableState
  reason?: string
  snapshot_path?: string
}

export interface CleaningOpenedEvent extends EventBase {
  type: 'cleaning_opened'
  table_id: string
  incident_id: string
  duration_ms: number
  reason?: string
  snapshot_path?: string
}

export interface CleaningResolvedEvent extends EventBase {
  type: 'cleaning_resolved'
  table_id: string
  incident_id: string
  duration_ms: number
  reason?: string
  snapshot_path?: string
}

export interface ReviewNeededEvent extends EventBase {
  type: 'review_needed'
  table_id: string
  incident_id: string
  duration_ms?: number
  reason?: string
  snapshot_path?: string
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

export type OperationalEvent = TableEvent | VisitorEvent | PotentialLocationIssueEvent
export type EventType = OperationalEvent['type']

export const TABLE_EVENT_TYPES = [
  'table_state',
  'cleaning_opened',
  'cleaning_resolved',
  'review_needed',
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
