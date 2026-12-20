/**
 * Validation at the data boundary. Every record from a fixture, file or API
 * response passes through `parseEvent` before it reaches the projection.
 * Errors name the location and the field, never the offending value.
 */
import {
  TABLE_EVENT_TYPES,
  TABLE_STATES,
  VISITOR_EVENT_TYPES,
  type EventSource,
  type OperationalEvent,
  type TableState,
} from './events'

export const SCHEMA_VERSION = '1.0'

export class EventValidationError extends Error {
  readonly where: string
  constructor(where: string, detail: string) {
    super(`${where}: ${detail}`)
    this.name = 'EventValidationError'
    this.where = where
  }
}

type Json = Record<string, unknown>

const COMMON = ['schema_version', 'event_id', 'run_id', 'camera_id', 'ts_ms', 'type', 'source', 'confidence']
const TABLE_OPTIONAL = ['reason', 'snapshot_path', 'producer_camera_id', 'producer_ts_ms']
const CLEANING_OPTIONAL = [...TABLE_OPTIONAL, 'dirty_since_ms']

const FIELDS: Record<string, { required: string[]; optional: string[]; sources: EventSource[] }> = {
  table_state: {
    required: ['table_id', 'state'],
    optional: ['prev_state', 'departure_ms', 'arrival_ms', ...TABLE_OPTIONAL],
    sources: ['table_pipeline'],
  },
  cleaning_opened: {
    required: ['table_id', 'incident_id', 'duration_ms'],
    optional: CLEANING_OPTIONAL,
    sources: ['table_pipeline'],
  },
  cleaning_resolved: {
    required: ['table_id', 'incident_id', 'duration_ms'],
    optional: [...CLEANING_OPTIONAL, 'clear_since_ms'],
    sources: ['table_pipeline'],
  },
  review_needed: {
    required: ['table_id', 'incident_id'],
    optional: ['duration_ms', ...CLEANING_OPTIONAL],
    sources: ['table_pipeline'],
  },
  cleaning_dismissed: {
    required: ['table_id', 'incident_id', 'duration_ms'],
    optional: CLEANING_OPTIONAL,
    sources: ['table_pipeline'],
  },
  potential_location_issue: {
    required: ['table_id', 'opportunity_count', 'selection_count'],
    optional: ['reason'],
    sources: ['analytics', 'table_pipeline'],
  },
  ...Object.fromEntries(
    VISITOR_EVENT_TYPES.map((type) => [
      type,
      { required: ['track_id'], optional: ['zone_id'], sources: ['visitor_pipeline' as const] },
    ]),
  ),
}

function isObject(value: unknown): value is Json {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function identifier(record: Json, key: string, where: string): string {
  const value = record[key]
  if (typeof value !== 'string' || value.length === 0 || value.length > 256 || /\s/.test(value)) {
    throw new EventValidationError(where, `field '${key}' must be a non-empty identifier without whitespace`)
  }
  return value
}

function strictInt(record: Json, key: string, where: string, min = 0): number {
  const value = record[key]
  if (typeof value !== 'number' || !Number.isSafeInteger(value) || value < min) {
    throw new EventValidationError(where, `field '${key}' must be an integer >= ${min}`)
  }
  return value
}

function optionalText(record: Json, key: string, where: string): void {
  if (key in record && typeof record[key] !== 'string') {
    throw new EventValidationError(where, `field '${key}' must be a string`)
  }
}

function tableState(record: Json, key: string, where: string): TableState {
  const value = record[key]
  if (typeof value !== 'string' || !(TABLE_STATES as readonly string[]).includes(value)) {
    throw new EventValidationError(where, `field '${key}' must be one of ${TABLE_STATES.join(', ')}`)
  }
  return value as TableState
}

/** Validate one normalized (schema 1.0) event, as returned by the backend API. */
export function parseEvent(raw: unknown, where: string): OperationalEvent {
  if (!isObject(raw)) throw new EventValidationError(where, 'event must be a JSON object')
  const type = raw.type
  if (typeof type !== 'string' || !(type in FIELDS)) {
    throw new EventValidationError(where, "field 'type' is missing or not a known event type")
  }
  const spec = FIELDS[type]!
  const allowed = new Set([...COMMON, ...spec.required, ...spec.optional])
  for (const key of Object.keys(raw)) {
    if (!allowed.has(key)) throw new EventValidationError(where, `unknown field '${key}' for type '${type}'`)
  }
  for (const key of ['event_id', 'run_id', 'camera_id']) identifier(raw, key, where)
  strictInt(raw, 'ts_ms', where)
  if (raw.schema_version !== SCHEMA_VERSION) {
    throw new EventValidationError(where, `field 'schema_version' must be "${SCHEMA_VERSION}"`)
  }
  if (typeof raw.source !== 'string' || !spec.sources.includes(raw.source as EventSource)) {
    throw new EventValidationError(where, `field 'source' must be one of ${spec.sources.join(', ')}`)
  }
  if ('confidence' in raw) {
    const c = raw.confidence
    if (typeof c !== 'number' || !Number.isFinite(c) || c < 0 || c > 1) {
      throw new EventValidationError(where, "field 'confidence' must be a number between 0 and 1")
    }
  }
  for (const key of spec.required) {
    if (!(key in raw)) throw new EventValidationError(where, `missing required field '${key}'`)
  }
  for (const key of ['table_id', 'incident_id', 'track_id', 'zone_id', 'producer_camera_id']) {
    if (key in raw) identifier(raw, key, where)
  }
  for (const key of ['reason', 'snapshot_path']) optionalText(raw, key, where)
  if ('duration_ms' in raw) strictInt(raw, 'duration_ms', where)
  const ts = raw.ts_ms as number
  if ('producer_ts_ms' in raw) strictInt(raw, 'producer_ts_ms', where)
  for (const key of ['departure_ms', 'arrival_ms', 'dirty_since_ms', 'clear_since_ms']) {
    if (key in raw && strictInt(raw, key, where) > ts) {
      throw new EventValidationError(where, `field '${key}' must not be later than 'ts_ms'`)
    }
  }
  if ('departure_ms' in raw && raw.state !== 'dirty') {
    throw new EventValidationError(where, "field 'departure_ms' is only allowed on a dirty table_state")
  }
  if ('arrival_ms' in raw && raw.state !== 'occupied') {
    throw new EventValidationError(where, "field 'arrival_ms' is only allowed on an occupied table_state")
  }

  if (type === 'table_state') {
    const state = tableState(raw, 'state', where)
    if ('prev_state' in raw && tableState(raw, 'prev_state', where) === state) {
      throw new EventValidationError(where, "field 'prev_state' must differ from 'state'")
    }
  }
  if (type === 'potential_location_issue') {
    const opportunities = strictInt(raw, 'opportunity_count', where, 1)
    const selections = strictInt(raw, 'selection_count', where)
    if (selections > opportunities) {
      throw new EventValidationError(where, "'selection_count' must not exceed 'opportunity_count'")
    }
  }
  return raw as unknown as OperationalEvent
}

/**
 * Read Otabek's table-pipeline JSONL handoff (INTEGRATION_CONTRACT.md).
 * Like the backend adapter, it adds only `schema_version` and `source`, keeps
 * every producer value and rejects records that already carry those fields.
 */
export function parseTablePipelineJsonl(text: string, sourceName: string): OperationalEvent[] {
  const events: OperationalEvent[] = []
  const lines = text.replace(/^\uFEFF/, '').split(/\r?\n/)
  lines.forEach((line, index) => {
    if (line.trim() === '') return
    const where = `${sourceName}:${index + 1}`
    let record: unknown
    try {
      record = JSON.parse(line)
    } catch {
      throw new EventValidationError(where, 'line is not valid JSON')
    }
    if (!isObject(record)) throw new EventValidationError(where, 'line must be a JSON object')
    for (const key of ['run_id', 'event_id', 'ts_ms', 'camera_id', 'type', 'table_id']) {
      if (!(key in record)) throw new EventValidationError(where, `missing required field '${key}'`)
    }
    if (!(TABLE_EVENT_TYPES as readonly string[]).includes(String(record.type))) {
      throw new EventValidationError(where, "field 'type' must be a table event type")
    }
    if ('schema_version' in record || 'source' in record || 'producer_camera_id' in record || 'producer_ts_ms' in record) {
      throw new EventValidationError(where, "producer records must not carry 'schema_version', 'source' or 'producer_camera_id'")
    }
    events.push(parseEvent({ ...record, schema_version: SCHEMA_VERSION, source: 'table_pipeline' }, where))
  })
  return events
}
