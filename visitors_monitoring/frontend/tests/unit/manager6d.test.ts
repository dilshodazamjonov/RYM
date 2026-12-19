import { describe, expect, it } from 'vitest'
import { lengthLabel } from '@/components/app/scope'
import { heatOpacity } from '@/data/layouts/heatScale'
import type { OperationalEvent } from '@/domain/events'
import { recentActivity } from '@/domain/visitorActivity'

const ev = (type: string, ts: number, track = 'G421-1'): OperationalEvent =>
  ({ schema_version: '1.0', event_id: `${type}-${ts}`, run_id: 'r', camera_id: 'G421', ts_ms: ts, source: 'visitor_pipeline', track_id: track, type }) as unknown as OperationalEvent

describe('scope wording', () => {
  it('states lengths in plain minutes or seconds', () => {
    expect(lengthLabel(300000)).toBe('5 min')
    expect(lengthLabel(119000)).toBe('2 min')
    expect(lengthLabel(45000)).toBe('45 s')
    expect(lengthLabel(0)).toBe('')
  })
})

describe('recent activity', () => {
  const events = [ev('cashier_visited', 8900), ev('exited', 79700), ev('entered', 177000), ev('track_lost', 287300), ev('cashier_visited', 284600)]

  it('lists only entries and counter visits up to the playhead, newest first', () => {
    expect(recentActivity(events, 300000, null).map((e) => [e.type, e.ts_ms])).toEqual([
      ['cashier_visited', 284600],
      ['entered', 177000],
      ['cashier_visited', 8900],
    ])
    expect(recentActivity(events, 176999, null).map((e) => e.ts_ms)).toEqual([8900])
  })

  it('filters by the selected card or map label', () => {
    expect(recentActivity(events, 300000, 'entries').map((e) => e.type)).toEqual(['entered'])
    expect(recentActivity(events, 300000, 'counter').map((e) => e.ts_ms)).toEqual([284600, 8900])
  })
})

describe('heat scale', () => {
  it('is zero only for cells without time and grows with time', () => {
    expect(heatOpacity(0, 10)).toBe(0)
    expect(heatOpacity(0.01, 10)).toBeGreaterThan(0)
    expect(heatOpacity(5, 10)).toBeLessThan(heatOpacity(10, 10))
    expect(heatOpacity(10, 10)).toBeLessThanOrEqual(1)
  })
})
