import type { OperationalEvent, VisitorEvent } from './events'

export type VisitorActivityEvent = VisitorEvent & { type: 'entered' | 'cashier_visited' }
export type ActivityFocus = 'entries' | 'counter' | null

/** Entries and counter visits applied by `atMs`, newest first (exits and lost tracks are Details only). */
export function recentActivity(events: readonly OperationalEvent[], atMs: number, focus: ActivityFocus): VisitorActivityEvent[] {
  return events
    .filter((e): e is VisitorActivityEvent => 'track_id' in e && (e.type === 'entered' || e.type === 'cashier_visited'))
    .filter((e) => e.ts_ms <= atMs)
    .filter((e) => (focus === 'entries' ? e.type === 'entered' : focus === 'counter' ? e.type === 'cashier_visited' : true))
    .reverse()
}
