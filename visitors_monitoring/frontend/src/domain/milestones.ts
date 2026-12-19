import type { Timeline } from './timeline'

export interface Milestone {
  atMs: number
  label: string
  tone: 'check' | 'good' | 'unknown'
}

/** Markers for one table, derived from its events (never hardcoded times). */
export function tableMilestones(timeline: Timeline, tableId: string | null): Milestone[] {
  if (!tableId) {
    // Visitor-only runs: mark gate crossings (counter interactions would clutter the scrubber).
    return timeline.events
      .filter((e) => e.type === 'entered' || e.type === 'exited')
      .map((e) => ({ atMs: e.ts_ms, label: e.type === 'entered' ? 'Entry' : 'Exit', tone: e.type === 'entered' ? 'good' : 'unknown' }))
  }
  const out: Milestone[] = []
  for (const e of timeline.events) {
    if (!('table_id' in e) || e.table_id !== tableId) continue
    if (e.type === 'table_state' && e.state === 'dirty') out.push({ atMs: e.ts_ms, label: 'Vacant', tone: 'check' })
    else if (e.type === 'table_state' && e.state === 'unknown') out.push({ atMs: e.ts_ms, label: 'No view', tone: 'unknown' })
    else if (e.type === 'cleaning_opened') out.push({ atMs: e.ts_ms, label: 'Alert', tone: 'check' })
    else if (e.type === 'review_needed') out.push({ atMs: e.ts_ms, label: 'Review', tone: 'unknown' })
    else if (e.type === 'cleaning_resolved') out.push({ atMs: e.ts_ms, label: 'Clear', tone: 'good' })
  }
  return out
}
