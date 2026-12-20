/**
 * Deterministic event timeline: deduplicated by (run_id, event_id) and sorted
 * by (ts_ms, event_id) in byte order, the same order the backend uses.
 */
import type { OperationalEvent } from './events'

export interface Diagnostic {
  code:
    | 'duplicate_conflict'
    | 'repeated_opening'
    | 'producer_duration_inconsistent'
    | 'event_after_end'
    | 'resolution_without_open'
    | 'table_mismatch'
  message: string
  eventId: string
  tsMs: number
}

export interface Timeline {
  events: readonly OperationalEvent[]
  /** Diagnostics found while preparing the timeline (not time dependent). */
  diagnostics: readonly Diagnostic[]
  duplicatesDropped: number
}

/** Byte-order comparison for ASCII identifiers; matches PostgreSQL COLLATE "C". */
export function compareIds(a: string, b: string): number {
  return a < b ? -1 : a > b ? 1 : 0
}

export function compareEvents(a: OperationalEvent, b: OperationalEvent): number {
  return a.ts_ms - b.ts_ms || compareIds(a.event_id, b.event_id)
}

function canonical(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(canonical).join(',')}]`
  if (value && typeof value === 'object') {
    const entries = Object.entries(value as Record<string, unknown>).sort(([a], [b]) => compareIds(a, b))
    return `{${entries.map(([k, v]) => `${JSON.stringify(k)}:${canonical(v)}`).join(',')}}`
  }
  return JSON.stringify(value)
}

export function buildTimeline(input: readonly OperationalEvent[]): Timeline {
  const byKey = new Map<string, { event: OperationalEvent; body: string }>()
  const diagnostics: Diagnostic[] = []
  let duplicatesDropped = 0
  for (const event of input) {
    const key = `${event.run_id}\u0000${event.event_id}`
    const body = canonical(event)
    const seen = byKey.get(key)
    if (!seen) {
      byKey.set(key, { event, body })
      continue
    }
    duplicatesDropped += 1
    if (seen.body !== body) {
      diagnostics.push({
        code: 'duplicate_conflict',
        message: `Event ${event.event_id} appears twice with different content; the first copy is kept.`,
        eventId: event.event_id,
        tsMs: event.ts_ms,
      })
    }
  }
  const events = [...byKey.values()].map((v) => v.event).sort(compareEvents)
  return { events, diagnostics, duplicatesDropped }
}

/** Number of events with ts_ms <= atMs (upper bound in a sorted timeline). */
export function countAtOrBefore(events: readonly OperationalEvent[], atMs: number): number {
  let lo = 0
  let hi = events.length
  while (lo < hi) {
    const mid = (lo + hi) >>> 1
    if (events[mid]!.ts_ms <= atMs) lo = mid + 1
    else hi = mid
  }
  return lo
}
