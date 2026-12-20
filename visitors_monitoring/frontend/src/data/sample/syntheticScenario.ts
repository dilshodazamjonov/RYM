/**
 * SYNTHETIC, ILLUSTRATIVE scenario for the 60-second cleaning demo.
 * Written by hand for the presentation; it is not CV output and not a recording.
 *
 * Story (table T04, Window row):
 *   0 s  guests seated   ·   5 s guests leave dishes behind
 *  35 s  cleaning request opens (producer delay: 30 s)
 *  50 s  camera confirms a clear surface, request resolves
 * The other tables give the floor some life. Every record follows schema 1.0.
 */
export const SAMPLE_RUN_ID = 'sample_shift'
export const SAMPLE_CAMERA_ID = 'dining'
export const SAMPLE_DURATION_MS = 60_000
export const SAMPLE_FOCUS_TABLE = 'T04'

type Row =
  | [ts: number, table: string, kind: 'state', state: string, prev: string | null, reason: string]
  | [ts: number, table: string, kind: 'opened' | 'resolved', durationMs: number, reason: string]
  | [ts: number, table: string, kind: 'review', reason: string]

const INITIAL: [string, string][] = [
  ['T01', 'occupied'],
  ['T02', 'clear'],
  ['T03', 'occupied'],
  ['T04', 'occupied'],
  ['T05', 'occupied'],
  ['T06', 'dirty'],
  ['T07', 'occupied'],
  ['T08', 'clear'],
  ['T09', 'dirty'],
  ['T10', 'occupied'],
  ['T11', 'occupied'],
  ['T12', 'clear'],
]

const ROWS: Row[] = [
  ...INITIAL.map(([table, state]): Row => [0, table, 'state', state, 'unknown', 'initial_observation']),
  [0, 'T06', 'opened', 41_000, 'dirty_threshold_exceeded'],
  [0, 'T09', 'opened', 30_000, 'dirty_threshold_exceeded'],
  [5_000, 'T04', 'state', 'dirty', 'occupied', 'departure_with_items'],
  [12_000, 'T12', 'state', 'occupied', 'clear', 'guests_seated'],
  [20_000, 'T06', 'review', 'reoccupied_before_clearing'],
  [20_000, 'T06', 'state', 'occupied', 'dirty', 'reoccupied_before_clearing'],
  [28_000, 'T09', 'resolved', 28_000, 'sustained_clear_verified'],
  [28_000, 'T09', 'state', 'clear', 'dirty', 'table_cleared'],
  [35_000, 'T04', 'opened', 30_000, 'dirty_threshold_exceeded'],
  [42_000, 'T02', 'state', 'occupied', 'clear', 'guests_seated'],
  [50_000, 'T04', 'resolved', 45_000, 'sustained_clear_verified'],
  [50_000, 'T04', 'state', 'clear', 'dirty', 'table_cleared'],
  [55_000, 'T08', 'state', 'occupied', 'clear', 'guests_seated'],
  [58_000, 'T10', 'state', 'clear', 'occupied', 'departure_clear'],
]

/** Opening time of each synthetic incident, used to derive stable incident ids. */
const OPENED_AT: Record<string, number> = { T06: 0, T09: 0, T04: 35_000 }

/** Raw schema-1.0 records. They still pass through `parseEvent` when loaded. */
export function syntheticScenarioRecords(): Record<string, unknown>[] {
  return ROWS.map((row) => {
    const [ts, table] = row
    const base = {
      schema_version: '1.0',
      run_id: SAMPLE_RUN_ID,
      camera_id: SAMPLE_CAMERA_ID,
      source: 'table_pipeline',
      ts_ms: ts,
      table_id: table,
      confidence: 1,
    }
    const incident = `syn_inc_${table}_${OPENED_AT[table] ?? 0}`
    switch (row[2]) {
      case 'state': {
        const [, , , state, prev, reason] = row
        return {
          ...base,
          event_id: `syn_t_${table}_${ts}`,
          type: 'table_state',
          state,
          ...(prev ? { prev_state: prev } : {}),
          reason,
        }
      }
      case 'opened':
      case 'resolved': {
        const [, , kind, durationMs, reason] = row
        return {
          ...base,
          event_id: `syn_c_${table}_${ts}_${kind}`,
          type: kind === 'opened' ? 'cleaning_opened' : 'cleaning_resolved',
          incident_id: incident,
          duration_ms: durationMs,
          reason,
        }
      }
      case 'review': {
        const [, , , reason] = row
        return { ...base, event_id: `syn_r_${table}_${ts}`, type: 'review_needed', incident_id: incident, reason }
      }
    }
  })
}
