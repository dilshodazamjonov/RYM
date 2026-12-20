/**
 * Stage 7 heatmap redesign (updated for Stage 8D): colour ramp, counter mask, zone traffic rows
 * and layer URLs. The 8D cell grid itself is covered by cafe8d.test.ts. Zone figures below are the REAL Stage 4C pipeline D export
 * (s4c_main_D_botsort_R, whole recording; outputs/analytics/stage_7/counter_coverage_s4c_main_D.json).
 */
import { describe, expect, it } from 'vitest'
import { parseMapLayer } from '@/components/app/mapLayer'
import type { Heatmap, Journeys } from '@/data/api/analytics'
import { G421_LAYOUT, boundingRect, maskedByCounter, trafficAreas } from '@/data/layouts/g421'
import { HEAT_RAMP, heatRgb, timeGrid } from '@/data/layouts/heatScale'
import { trafficHeadline, zoneRows } from '@/domain/zoneTraffic'

/** WCAG relative luminance, enough to check that the ramp darkens monotonically. */
function luminance([r, g, b]: readonly number[]): number {
  const lin = (c: number) => {
    const s = c / 255
    return s <= 0.04045 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4
  }
  return 0.2126 * lin(r!) + 0.7152 * lin(g!) + 0.0722 * lin(b!)
}

describe('white-to-deep-red ramp', () => {
  it('darkens monotonically from none to most (readable in greyscale)', () => {
    const steps = Array.from({ length: 41 }, (_, i) => luminance(heatRgb(i / 40)))
    for (let i = 1; i < steps.length; i += 1) expect(steps[i]!).toBeLessThan(steps[i - 1]!)
    expect(HEAT_RAMP[0]![1]).toEqual([255, 255, 255]) // zero is white
    expect(HEAT_RAMP.at(-1)![1][0]).toBeGreaterThan(HEAT_RAMP.at(-1)![1][2]) // the hot end is red
  })
})

describe('time cells and the counter mask', () => {
  const W = 32
  const H = 18
  const empty = () => Array.from({ length: H }, () => Array<number>(W).fill(0))

  it('keeps hidden (staff-side) time off the customer side and in the total', () => {
    const cells = empty()
    // Time inside the solid counter (col 2, row 14: centre x 0.08, y 0.81) only.
    cells[14]![2] = 50
    expect(maskedByCounter(G421_LAYOUT, 2, 14, W, H)).toBe(true)
    const g = timeGrid({ grid: { width: W, height: H }, cells }, (c, r) => maskedByCounter(G421_LAYOUT, c, r, W, H))
    expect(g.max).toBe(0)
    expect(g.counts.heat).toBe(0)
    expect(g.total).toBe(50)
    expect(g.hiddenTotal).toBe(50)
    expect(g.drawnTotal).toBe(0)
  })

  it('colours exactly the API cell and nothing around it', () => {
    const cells = empty()
    cells[9]![20] = 30
    const g = timeGrid({ grid: { width: W, height: H }, cells })
    const hot = g.cells.filter((c) => c.state === 'heat')
    expect(hot).toHaveLength(1)
    expect(hot[0]).toMatchObject({ col: 20, row: 9, value: 30, level: 1 })
    expect(g.cells.filter((c) => c.state === 'zero')).toHaveLength(W * H - 1)
  })
})

const D_JOURNEYS = {
  run_id: 's4c_main_D_botsort_R',
  camera_id: 'G421',
  timeline: { as_of_ms: 300_000 },
  counter_interactions: 11,
  counter_tracker_identities: 10,
  zones: [
    { zone_id: 'coffee', kind: 'coffee', qualified_stays: 11, active_stays: 0, tracker_identities: 10, dwell_ms_total: 172_600, completed_stays: { count: 10, median_ms: 6200 } },
    { zone_id: 'counter', kind: 'counter', qualified_stays: 11, active_stays: 0, tracker_identities: 10, dwell_ms_total: 287_400, completed_stays: { count: 11, median_ms: 22_300 } },
    { zone_id: 'lounge', kind: 'lounge', qualified_stays: 39, active_stays: 0, tracker_identities: 32, dwell_ms_total: 659_600, completed_stays: { count: 39, median_ms: 4800 } },
    { zone_id: 'queue', kind: 'queue', qualified_stays: 25, active_stays: 0, tracker_identities: 17, dwell_ms_total: 612_300, completed_stays: { count: 25, median_ms: 12_500 } },
    { zone_id: 'tables', kind: 'seating', qualified_stays: 59, active_stays: 0, tracker_identities: 53, dwell_ms_total: 821_700, completed_stays: { count: 59, median_ms: 8300 } },
  ],
} as unknown as Journeys

const D_HEAT = {
  zone_located_person_seconds: { coffee: 172.6, counter: 219.6, lounge: 661.9, queue: 616.5, tables: 825.8 },
} as unknown as Heatmap

describe('zone traffic on the real D export', () => {
  const rows = zoneRows(D_JOURNEYS, D_HEAT)

  it('reports the measured counter visits and keeps the queue diagnostic out', () => {
    expect(rows.map((r) => r.zoneId)).toEqual(['counter', 'tables', 'lounge', 'coffee'])
    const counter = rows.find((r) => r.zoneId === 'counter')!
    expect(counter.visits).toBe(11)
    expect(counter.share).toBeCloseTo(11 / 120, 5)
  })

  it('marks the counter as partly seen (76 % located) and the other areas as fully seen', () => {
    const counter = rows.find((r) => r.zoneId === 'counter')!
    expect(counter.locatedShare).toBeCloseTo(219.6 / 287.4, 3)
    expect(counter.coverage).toBe('partial')
    expect(rows.filter((r) => r.zoneId !== 'counter').every((r) => r.coverage === 'full')).toBe(true)
  })

  it('says it plainly, without people or customers as units', () => {
    const text = trafficHeadline(rows)
    expect(text).toBe('Seating had the most recorded visits (49%). The service counter had 11.')
    expect(text).not.toMatch(/customer|people|visitor/i)
  })

  it('the counter follows the counter visit events on the replay timeline (event time)', () => {
    // At 02:50 the 7th counter stay (G421-171) has started (168.0 s) but qualifies only at 171.0 s:
    // the API reports 6 qualified stays, while the Counter visits card shows the 7 events.
    const at170 = { ...D_JOURNEYS, timeline: { as_of_ms: 170_000 }, zones: D_JOURNEYS.zones.map((z) => (z.zone_id === 'counter' ? { ...z, qualified_stays: 6 } : z)) } as Journeys
    expect(zoneRows(at170, D_HEAT).find((r) => r.zoneId === 'counter')!.visits).toBe(6)
    expect(zoneRows(at170, D_HEAT, true, 7).find((r) => r.zoneId === 'counter')!.visits).toBe(7)
    // Other areas keep their qualified stays.
    expect(zoneRows(at170, D_HEAT, true, 7).find((r) => r.zoneId === 'tables')!.visits).toBe(59)
    // Whole recording: both sources agree.
    expect(zoneRows(D_JOURNEYS, D_HEAT, true, 11).find((r) => r.zoneId === 'counter')!.visits).toBe(11)
  })

  it('unknown coverage on an API without per-zone located time', () => {
    const old = zoneRows(D_JOURNEYS, { zone_located_person_seconds: undefined } as unknown as Heatmap)
    expect(old.every((r) => r.coverage === 'unknown' && r.locatedMs === null)).toBe(true)
  })
})

describe('layout and URLs', () => {
  it('draws the counter area as the bounding box of the config service area', () => {
    const counter = trafficAreas(G421_LAYOUT).find((a) => a.zoneId === 'counter')!
    expect(counter.rect).toEqual(boundingRect(G421_LAYOUT.serviceArea))
    expect(counter.rect).toEqual({ x0: 0.181, y0: 0.739, x1: 0.325, y1: 1 })
    // The customer side never overlaps the solid counter.
    expect(counter.rect.x0).toBeGreaterThanOrEqual(G421_LAYOUT.counter.x1)
  })

  it('opens Time spent by default (8D) and keeps old links working', () => {
    expect(parseMapLayer(null)).toBe('time')
    expect(parseMapLayer('traffic')).toBe('traffic')
    expect(parseMapLayer('layout')).toBe('traffic')
    expect(parseMapLayer('heatmap')).toBe('time')
    expect(parseMapLayer('time')).toBe('time')
    expect(parseMapLayer('camera')).toBe('camera')
  })
})
