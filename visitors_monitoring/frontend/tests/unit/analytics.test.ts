/**
 * Regression tests against the real Stage 5B.1 responses in
 * visitors_monitoring/outputs/analytics/examples (read-only fixtures written from live HTTP).
 */
import { existsSync, readFileSync } from 'node:fs'
import path from 'node:path'
import { describe, expect, it } from 'vitest'
import {
  fetchIncidents,
  fetchOverview,
  fetchSnapshot,
  fetchTables,
  fetchTimeseries,
  fetchVisitors,
  type AnalyticsSnapshot,
} from '@/data/api/analytics'
import { loadApiRun } from '@/data/api/apiRun'
import type { ApiRun, FetchLike } from '@/data/api/client'
import { reconcile } from '@/data/api/reconcile'
import { managerMetricsFromSnapshot } from '@/data/api/snapshotMetrics'
import { loadContractRun } from '@/data/contract/contractSample'
import { project } from '@/domain/projection'

const DIR = path.resolve(import.meta.dirname, '../../../outputs/analytics/examples')
const has = existsSync(DIR)
const fixture = (name: string) => JSON.parse(readFileSync(path.join(DIR, name), 'utf8'))

/** Serves example files by route and as_of_ms, and records every requested URL. */
function examplesFetch(calls: string[] = []): FetchLike {
  return async (url) => {
    calls.push(url)
    const u = new URL(url, 'http://x')
    const run = u.pathname.split('/')[4]
    const section = u.pathname.split('/').at(-1)
    const asOf = u.searchParams.get('as_of_ms')
    if (run === 'unknown') return new Response(JSON.stringify(fixture('error_unknown_run.json')), { status: 404 })
    if (section === 'timeseries' && u.searchParams.get('bucket_ms') === '7000') {
      return new Response(JSON.stringify(fixture('error_bad_bucket.json')), { status: 422 })
    }
    const prefix = run === 'demo1' ? 'demo1' : 'g421'
    const candidates =
      section === 'timeseries'
        ? [asOf === '90000' ? `${prefix}_timeseries_30s_as_of_90000.json` : `${prefix}_timeseries_10s.json`, `${prefix}_timeseries_30s.json`]
        : [`${prefix}_${section}_as_of_${asOf}.json`, `${prefix}_${section}_default.json`]
    const name = candidates.find((c) => existsSync(path.join(DIR, c)))
    if (!name && section === 'visitors' && prefix === 'demo1') {
      // No demo1 visitors example exists; derive it from the overview example at the same instant.
      const o = fixture(`demo1_overview_as_of_${asOf}.json`)
      const derived = { run_id: o.run_id, camera_id: o.camera_id, timeline: o.timeline, cameras: o.visitors, unavailable_metrics: o.unavailable_metrics, notes: [] }
      return new Response(JSON.stringify(derived), { status: 200 })
    }
    if (!name) return new Response(JSON.stringify({ error: { code: 'not_in_fixtures', message: name ?? section } }), { status: 404 })
    return new Response(readFileSync(path.join(DIR, name), 'utf8'), { status: 200 })
  }
}

const apiRun: ApiRun = {
  run_id: 'demo1',
  mode: 'recorded',
  status: 'created',
  started_at_utc: null,
  duration_ms: null,
  metadata: {
    camera_inventory: {
      hall: {
        source: 'sample_camera_hall.json',
        tables: [
          { table_id: 'T01', zone: 'window', seat_count: 4, excluded: false },
          { table_id: 'T02', zone: 'center', seat_count: 2, excluded: false },
          { table_id: 'T04', zone: 'window', seat_count: 4, excluded: false },
        ],
      },
    },
  },
  created_at: '2026-12-19T00:00:00Z',
  updated_at: '2026-12-19T00:00:00Z',
}

describe.skipIf(!has)('analytics client on the real 5B.1 examples', () => {
  const fetchImpl = examplesFetch()

  it('validates every section and sends as_of_ms, camera_id, status and bucket_ms', async () => {
    const calls: string[] = []
    const f = examplesFetch(calls)
    const scope = { runId: 'demo1', cameraId: 'hall', asOfMs: 90000 }
    const overview = await fetchOverview(scope, { fetchImpl: f, baseUrl: '' })
    expect(overview.attention[0]?.message).toBe('Table T04: cleaning requested 14 s ago')
    const incidents = await fetchIncidents(scope, ['open', 'review'], { fetchImpl: f, baseUrl: '' })
    expect(incidents.incidents[0]?.elapsed_since_open_ms).toBe(14000)
    expect((await fetchTables(scope, { fetchImpl: f, baseUrl: '' })).tables).toHaveLength(3)
    expect((await fetchTimeseries(scope, 30000, { fetchImpl: f, baseUrl: '' })).buckets.at(-1)?.end_ms).toBe(90000)
    expect(calls[1]).toContain('as_of_ms=90000&camera_id=hall&status=open&status=review')
    expect(calls[3]).toContain('bucket_ms=30000')
  })

  it('surfaces structured errors with their code', async () => {
    await expect(fetchOverview({ runId: 'unknown', cameraId: 'hall', asOfMs: 0 }, { fetchImpl, baseUrl: '' })).rejects.toMatchObject({
      kind: 'http',
      status: 404,
      code: 'run_not_found',
    })
    await expect(
      fetchTimeseries({ runId: 'demo1', cameraId: 'hall', asOfMs: 0 }, 7000 as never, { fetchImpl, baseUrl: '' }),
    ).rejects.toMatchObject({ status: 422, code: 'invalid_query' })
  })

  it('rejects payloads missing required fields', async () => {
    const bad: FetchLike = async () => new Response(JSON.stringify({ run_id: 'demo1', timeline: { as_of_ms: 0 } }), { status: 200 })
    await expect(fetchOverview({ runId: 'demo1', cameraId: 'hall', asOfMs: 0 }, { fetchImpl: bad, baseUrl: '' })).rejects.toMatchObject({
      kind: 'payload',
    })
  })
})

describe.skipIf(!has)('local replay reconciles with the API snapshots', () => {
  const contract = loadContractRun()
  const run = loadApiRun(apiRun, contract.timeline.events, 'hall')

  async function snapshotAt(asOfMs: number): Promise<AnalyticsSnapshot> {
    return fetchSnapshot({ runId: 'demo1', cameraId: 'hall', asOfMs }, { fetchImpl: examplesFetch(), baseUrl: '' })
  }

  it.each([2000, 31000, 76000, 90000, 119000])('matches at %i ms', async (t) => {
    const snap = await snapshotAt(t)
    const known = run.tables.map((x) => ({ runId: x.runId, cameraId: x.cameraId, tableId: x.tableId }))
    const r = reconcile(project(run.timeline, t, [], known), snap)
    expect(r.problems).toEqual([])
    expect(r.status).toBe('match')
  })

  it('reports a mismatch instead of hiding it', async () => {
    const snap = await snapshotAt(90000)
    const r = reconcile(project(run.timeline, 90000).atMs === 90000 ? project(run.timeline, 75999) : null, { ...snap, asOfMs: 75999 })
    expect(r.status).toBe('mismatch')
  })

  it('latest-event timeline without a tail, zones and verified hall geometry from run metadata', () => {
    expect(run.durationMs).toBe(119000)
    expect(run.timelineLabel).toBe('Ends at latest event')
    expect(run.tables.map((t) => `${t.tableId}:${t.zone}`)).toEqual(['T01:Window', 'T02:Center', 'T04:Window'])
    expect(run.geometry?.width).toBe(1280)
    const g421 = loadApiRun({ ...apiRun, run_id: 'x', metadata: {} }, [], 'G421')
    expect(g421.geometry).toBeNull()
  })

  it('maps manager metrics from the snapshot only', async () => {
    const m = managerMetricsFromSnapshot(run, await snapshotAt(119000), null)
    expect(m.occupied).toMatchObject({ status: 'value', value: '0 / 3', provenance: 'api' })
    expect(m.timeToClear).toMatchObject({ status: 'value', value: '43s' })
    expect(m.entries.status).toBe('unavailable')
    expect(m.queueWait.status).toBe('unavailable')
    expect(m.utilization.entries.find((e) => e.tableId === 'T01')?.pct).toBe(69.23)
    expect(m.utilization.entries.find((e) => e.tableId === 'T04')?.pct).toBe(24.79)
    expect(managerMetricsFromSnapshot(run, null, 'boom').occupied).toMatchObject({ status: 'unavailable' })
  })

  it('G421 visitor totals stay per camera; a valid zero stays zero', () => {
    const visitors = fixture('g421_visitors_default.json')
    const overview = fixture('g421_overview_default.json')
    const g421 = loadApiRun({ ...apiRun, run_id: 've3_g421_cal_final_full', metadata: {} }, [], 'G421')
    const snap = {
      overview,
      visitors,
      tables: { tables: [], counts: overview.tables },
      incidents: { incidents: [] },
      timeseries: fixture('g421_timeseries_30s.json'),
      asOfMs: 265700,
    } as unknown as AnalyticsSnapshot
    const m = managerMetricsFromSnapshot(g421, snap, null)
    expect(m.visitorEvents).toMatchObject({ entries: 2, exits: 1, cashierVisitEvents: 12, tracksWithCashierVisit: 10, trackLostEvents: 2 })
    expect(m.entries).toMatchObject({ status: 'value', value: '2' })
    expect(m.occupied.status).toBe('unavailable')
    const v60 = fixture('g421_visitors_as_of_60000.json').cameras[0]
    expect(v60).toMatchObject({ entries: 1, exits: 0, cashier_visit_events: 3 })
    // Empty run: no camera entry rather than invented zeros.
    expect(fixture('g420_visitors_default_empty_run.json').cameras).toEqual([])
  })
})

describe('chart bucket choice', () => {
  it('uses the smallest allowed bucket with at most 12 bars', async () => {
    const { chooseBucket } = await import('@/data/api/analytics')
    expect(chooseBucket(119000)).toBe(10000)
    expect(chooseBucket(265700)).toBe(30000)
    expect(chooseBucket(0)).toBe(5000)
  })
})

describe.skipIf(!has)('visitors and overview fixtures parse', () => {
  it('visitors at 180 s', async () => {
    const v = await fetchVisitors({ runId: 've3_g421_cal_final_full', cameraId: 'G421', asOfMs: 180000 }, { fetchImpl: examplesFetch(), baseUrl: '' })
    expect(v.cameras[0]).toMatchObject({ entries: 1, exits: 1, cashier_visit_events: 9, tracks_with_cashier_visit: 8 })
  })
})
