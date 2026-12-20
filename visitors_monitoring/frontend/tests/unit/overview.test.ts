/**
 * Manager Overview (dashboard refinement): trends, busiest interval, table figures and the
 * deterministic insights. Bucket values mirror the API answers for the café run
 * (s4c_main_D_botsort_R, 30 s buckets) and the scripted dining hall (demo1, 10 s buckets).
 */
import { describe, expect, it } from 'vitest'
import type { Bucket, TableSnapshot } from '@/data/api/analytics'
import { averageTableStay, customerTrend, occupancy, overviewInsights, tableTrend, type InsightInput } from '@/domain/overview'

function bucket(start: number, size: number, v: Partial<Bucket>): Bucket {
  return {
    start_ms: start,
    end_ms: start + size,
    end_inclusive: false,
    entries: 0,
    exits: 0,
    cashier_visits: 0,
    track_lost: 0,
    occupied_tables: 0,
    available_tables: 0,
    dirty_tables: 0,
    unknown_tables: 0,
    active_incidents: 0,
    ...v,
  }
}

// Café run D: [entries, counter visits] per 30 s bucket over 5 min.
const CAFE: [number, number][] = [[0, 1], [0, 2], [0, 0], [0, 0], [0, 3], [1, 1], [0, 1], [1, 1], [0, 1], [0, 1]]
const cafeBuckets = CAFE.map(([e, c], i) => bucket(i * 30_000, 30_000, { entries: e, cashier_visits: c }))

function table(id: string, occupiedMs: number, observedMs: number, episodes: { count: number; mean_ms: number | null } | undefined, pct: number | null): TableSnapshot {
  return {
    camera_id: 'hall',
    table_id: id,
    zone: null,
    seat_count: null,
    observed: true,
    current_state: 'clear',
    state_since_ms: null,
    available: true,
    requires_attention: false,
    active_incident_id: null,
    utilization: {
      window_ms: observedMs,
      unobserved_ms: 0,
      occupied_ms: occupiedMs,
      unknown_ms: 0,
      reliable_observed_ms: observedMs,
      occupancy_pct: pct,
      observation_coverage_pct: 100,
      completed_occupancy_episodes: episodes && { ...episodes, median_ms: episodes.mean_ms, min_ms: episodes.mean_ms, max_ms: episodes.mean_ms },
    },
  }
}

const base: InsightInput = { atMs: 300_000, summary: true, customer: null, tables: null, areas: null, occupancy: null, requests: null }

describe('customer trend', () => {
  it('keeps the API buckets and finds the busiest interval (most entries plus counter visits)', () => {
    const t = customerTrend(cafeBuckets, 30_000, 300_000)
    expect(t.points).toHaveLength(10)
    expect(t.points[4]).toMatchObject({ startMs: 120_000, endMs: 150_000, label: '02:00', values: [0, 3] })
    expect(t.busiest).toBe(4)
    expect(t.ties).toBe(0)
  })

  it('stops at the as-of instant and reports no busiest interval when nothing happened', () => {
    expect(customerTrend(cafeBuckets, 30_000, 60_000).points).toHaveLength(2)
    const empty = customerTrend([bucket(0, 30_000, {}), bucket(30_000, 30_000, {})], 30_000)
    expect(empty.busiest).toBeNull()
    expect(overviewInsights({ ...base, customer: empty })).toEqual([])
  })

  it('reports ties instead of hiding them', () => {
    const t = customerTrend([bucket(0, 30_000, { cashier_visits: 2 }), bucket(30_000, 30_000, { entries: 1, cashier_visits: 1 })], 30_000)
    expect(t.busiest).toBe(0)
    expect(t.ties).toBe(1)
    expect(overviewInsights({ ...base, customer: t }).find((i) => i.id === 'busiest-period')?.text).toBe(
      'The busiest recorded period was 00:00–00:30, with 2 counter visits (1 other period matched it).',
    )
  })
})

describe('table figures', () => {
  // demo1 as of 01:59: T01 one completed stay of 81 s; T04 still had guests at its last observation.
  const tables = [table('T01', 81_000, 117_000, { count: 1, mean_ms: 81_000 }, 69.23), table('T02', 0, 109_000, { count: 0, mean_ms: null }, 0), table('T04', 29_000, 117_000, { count: 0, mean_ms: null }, 24.79)]

  it('averages completed stays across tables, weighted by their counts', () => {
    expect(averageTableStay(tables)).toEqual({ count: 1, meanMs: 81_000 })
    const two = [table('A', 0, 1, { count: 2, mean_ms: 60_000 }, 0), table('B', 0, 1, { count: 1, mean_ms: 90_000 }, 0)]
    expect(averageTableStay(two)).toEqual({ count: 3, meanMs: 70_000 })
  })

  it('never turns a missing measurement into zero', () => {
    expect(averageTableStay([table('A', 0, 1, undefined, null)])).toEqual({ count: 0, meanMs: null })
    expect(occupancy([table('A', 0, 0, undefined, null)]).pct).toBeNull()
    expect(occupancy([]).pct).toBeNull()
  })

  it('takes the occupied share of all reliably observed table time', () => {
    const o = occupancy(tables)
    expect(o.pct).toBeCloseTo((100 * 110_000) / 343_000, 6)
    expect(o.perTable.map((t) => t.pct)).toEqual([69.23, 0, 24.79])
  })

  it('labels occupied tables by the end of each interval', () => {
    const t = tableTrend([bucket(0, 10_000, { occupied_tables: 1 }), bucket(10_000, 10_000, { occupied_tables: 2 }), bucket(20_000, 10_000, { occupied_tables: 2 })], 10_000)
    expect(t.points.map((p) => p.label)).toEqual(['00:10', '00:20', '00:30'])
    expect(t.busiest).toBe(1)
    expect(overviewInsights({ ...base, tables: t }).map((i) => i.text)).toEqual(['Table occupancy peaked at 00:20, with 2 tables occupied (1 other interval matched it).'])
  })
})

describe('insights', () => {
  it('café run D: busiest period, counter spread and the area with the most time', () => {
    const out = overviewInsights({
      ...base,
      customer: customerTrend(cafeBuckets, 30_000, 300_000),
      areas: [
        { label: 'Service counter', dwellMs: 287_000 },
        { label: 'Seating', dwellMs: 822_000 },
        { label: 'Lounge', dwellMs: 660_000 },
        { label: 'Coffee station', dwellMs: 173_000 },
      ],
    })
    expect(out.map((i) => i.text)).toEqual([
      'The busiest recorded period was 02:00–02:30, with 3 counter visits.',
      'Counter visits were recorded in 8 of 10 intervals.',
      'Seating recorded the most time spent (13m 42s observed).',
    ])
  })

  it('a waiting request comes first and names the table and the wait', () => {
    const out = overviewInsights({ ...base, atMs: 80_000, summary: false, requests: { raised: 1, completed: 0, open: [{ tableId: 'T04', state: 'waiting', openedAtMs: 76_000 }] } })
    expect(out[0]).toEqual({ id: 'waiting-T04', tone: 'attention', text: 'Table 04 has been waiting for cleaning for 4s.' })
    const end = overviewInsights({ ...base, atMs: 119_000, requests: { raised: 1, completed: 0, open: [{ tableId: 'T04', state: 'waiting', openedAtMs: 76_000 }] } })
    expect(end[0]?.text).toBe('Table 04 was still waiting for cleaning at the end of the recording, 43s after the alert.')
  })

  it('says "completed" only when staff completed every request', () => {
    const done = overviewInsights({ ...base, requests: { raised: 2, completed: 2, open: [] } })
    expect(done.map((i) => i.text)).toEqual(['All 2 cleaning requests were completed.'])
    // Without staff data (no shared session) completion is unknown: only "nothing outstanding".
    const unknown = overviewInsights({ ...base, atMs: 119_000, requests: { raised: 1, completed: null, open: [] } })
    expect(unknown.map((i) => i.text)).toEqual(['No cleaning request is outstanding at 01:59.'])
    const none = overviewInsights({ ...base, atMs: 60_000, requests: { raised: 0, completed: 0, open: [] } })
    expect(none.map((i) => i.text)).toEqual(['No cleaning request was raised by 01:00.'])
  })

  it('in-progress requests are reported, not counted as waiting', () => {
    const out = overviewInsights({ ...base, summary: false, requests: { raised: 1, completed: 0, open: [{ tableId: 'T04', state: 'in_progress', openedAtMs: 76_000 }] } })
    expect(out.map((i) => i.id)).toEqual(['in-progress'])
  })

  it('names the most occupied table only from validated figures and never claims more than four statements', () => {
    expect(overviewInsights({ ...base, occupancy: [{ tableId: 'T01', pct: 69.23 }, { tableId: 'T04', pct: 24.79 }, { tableId: 'T02', pct: 0 }] })[0]?.text).toBe(
      'Table 01 was occupied for the largest share of observed time (69%).',
    )
    expect(overviewInsights({ ...base, occupancy: [{ tableId: 'T02', pct: null }] })).toEqual([])
    const many = overviewInsights({
      ...base,
      customer: customerTrend(cafeBuckets, 30_000),
      areas: [{ label: 'Seating', dwellMs: 1 }],
      occupancy: [{ tableId: 'T01', pct: 50 }],
      requests: { raised: 3, completed: 0, open: [{ tableId: 'T01', state: 'waiting', openedAtMs: 0 }, { tableId: 'T02', state: 'waiting', openedAtMs: 1 }, { tableId: 'T03', state: 'in_progress', openedAtMs: 2 }] },
    })
    expect(many).toHaveLength(4)
    expect(many.slice(0, 2).map((i) => i.tone)).toEqual(['attention', 'attention'])
  })
})
