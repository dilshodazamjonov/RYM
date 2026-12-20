import { describe, expect, it } from 'vitest'
import { ApiError, fetchRunEvents, fetchRuns, type FetchLike } from '@/data/api/client'
import { loadApiRun } from '@/data/api/apiRun'
import { computeManagerMetrics } from '@/domain/metrics'
import { project } from '@/domain/projection'
import { loadContractRun } from '@/data/contract/contractSample'

const contract = loadContractRun()
const events = contract.timeline.events

function mockFetch(pages: Record<string, unknown>, calls: string[] = []): FetchLike {
  return async (url) => {
    calls.push(url)
    const key = Object.keys(pages).find((k) => url.endsWith(k))
    if (!key) return new Response(JSON.stringify({ error: { code: 'run_not_found', message: 'Run not found' } }), { status: 404 })
    return new Response(JSON.stringify(pages[key]), { status: 200 })
  }
}

const run = {
  run_id: 'demo1',
  mode: 'recorded',
  status: 'completed',
  started_at_utc: null,
  duration_ms: 120000,
  metadata: {},
  created_at: '2026-12-19T09:00:00Z',
  updated_at: '2026-12-19T09:00:00Z',
}

describe('runs adapter', () => {
  it('follows next_cursor until null', async () => {
    const calls: string[] = []
    const fetchImpl = mockFetch(
      {
        '/api/v1/runs?limit=200': { items: [run], next_cursor: 'run1.a' },
        '/api/v1/runs?limit=200&cursor=run1.a': { items: [{ ...run, run_id: 'demo2' }], next_cursor: null },
      },
      calls,
    )
    const runs = await fetchRuns({ fetchImpl, baseUrl: '' })
    expect(runs.map((r) => r.run_id)).toEqual(['demo1', 'demo2'])
    expect(calls).toHaveLength(2)
  })

  it('reports an unreachable API as a network error (no sample fallback)', async () => {
    const fetchImpl: FetchLike = async () => {
      throw new TypeError('Failed to fetch')
    }
    await expect(fetchRuns({ fetchImpl })).rejects.toMatchObject({ kind: 'network' })
  })

  it('surfaces the API error code', async () => {
    await expect(fetchRunEvents('missing', { fetchImpl: mockFetch({}) })).rejects.toMatchObject({ kind: 'http', status: 404, code: 'run_not_found' })
  })

  it('rejects malformed runs', async () => {
    const fetchImpl = mockFetch({ '/api/v1/runs?limit=200': { items: [{ ...run, mode: 'weird' }], next_cursor: null } })
    await expect(fetchRuns({ fetchImpl })).rejects.toBeInstanceOf(ApiError)
  })
})

describe('events adapter', () => {
  const p1 = events.slice(0, 4)
  const p2 = events.slice(3, 8) // overlaps by one event: must be deduplicated
  const p3 = events.slice(8)
  const base = '/api/v1/runs/demo1/events?limit=1000'

  it('consumes all pages with omitted next_cursor on the last page and dedupes', async () => {
    const fetchImpl = mockFetch({
      [base]: { items: p1, next_cursor: 'ev1.a' },
      [`${base}&cursor=ev1.a`]: { items: p2, next_cursor: 'ev1.b' },
      [`${base}&cursor=ev1.b`]: { items: p3 },
    })
    const result = await fetchRunEvents('demo1', { fetchImpl })
    expect(result.pages).toBe(3)
    expect(result.duplicatesDropped).toBe(1)
    expect(result.events.map((e) => e.event_id)).toEqual(events.map((e) => e.event_id))
  })

  it('also accepts next_cursor: null on the last page', async () => {
    const fetchImpl = mockFetch({ [base]: { items: events, next_cursor: null } })
    expect((await fetchRunEvents('demo1', { fetchImpl })).events).toHaveLength(11)
  })

  it('rejects invalid events with a useful location', async () => {
    const bad = [{ ...events[0], ts_ms: '2000' }]
    const fetchImpl = mockFetch({ [base]: { items: bad } })
    await expect(fetchRunEvents('demo1', { fetchImpl })).rejects.toThrow(/page 1 item 1.*ts_ms/)
  })

  it('rejects events from another run and repeated cursors', async () => {
    const other = mockFetch({ [base]: { items: [{ ...events[0], run_id: 'other' }] } })
    await expect(fetchRunEvents('demo1', { fetchImpl: other })).rejects.toThrow(/belongs to run other/)
    const loop = mockFetch({ [base]: { items: p1, next_cursor: 'ev1.a' }, [`${base}&cursor=ev1.a`]: { items: [], next_cursor: 'ev1.a' } })
    await expect(fetchRunEvents('demo1', { fetchImpl: loop })).rejects.toThrow(/repeated a cursor/)
  })

  it('stops when aborted', async () => {
    const controller = new AbortController()
    const fetchImpl: FetchLike = (_url, init) =>
      new Promise((_resolve, reject) => {
        init?.signal?.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')))
      })
    const pending = fetchRunEvents('demo1', { fetchImpl, signal: controller.signal })
    controller.abort()
    await expect(pending).rejects.toMatchObject({ kind: 'aborted' })
  })

  it('builds a per-camera view; manager metrics are unavailable without visitor events', () => {
    const loaded = loadApiRun({ ...run, mode: 'recorded', status: 'completed' } as never, events, 'hall')
    expect(loaded.durationMs).toBe(120000)
    expect(loaded.tables.map((t) => t.tableId)).toEqual(['T01', 'T02', 'T04'])
    // Stage 8B.1: with camera verification on, the time to clear is the camera's confirmation;
    // in the MVP default it is the staff completion, and nobody pressed a button here.
    const m = computeManagerMetrics(loaded, project(loaded.timeline, 119_000, [], [], { cameraVerification: true }))
    expect(computeManagerMetrics(loaded, project(loaded.timeline, 119_000)).timeToClear).toMatchObject({ status: 'empty', value: '—' })
    expect(m.entries.status).toBe('unavailable')
    expect(m.queueWait.status).toBe('unavailable')
    expect(m.occupied).toMatchObject({ status: 'value', value: '0 / 3' })
    expect(m.timeToClear).toMatchObject({ status: 'value', value: '43s' })
  })

  it('keeps cameras separate and a valid zero stays zero', () => {
    const v = (id: string, cam: string, type: string, ts: number, track: string) => ({
      schema_version: '1.0', event_id: id, run_id: 'demo1', camera_id: cam, ts_ms: ts, source: 'visitor_pipeline', type, track_id: track,
    })
    const visitorEvents = [
      v('a', 'G420', 'entered', 1000, 'G420-1'),
      v('b', 'G421', 'cashier_visited', 2000, 'G421-1'),
    ] as never[]
    const g421 = loadApiRun(run as never, visitorEvents, 'G421')
    const m = computeManagerMetrics(g421, project(g421.timeline, 10_000))
    expect(m.entries).toMatchObject({ status: 'value', value: '0' })
    const g420 = loadApiRun(run as never, visitorEvents, 'G420')
    expect(computeManagerMetrics(g420, project(g420.timeline, 10_000)).entries).toMatchObject({ value: '1' })
  })
})
