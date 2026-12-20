import { readFileSync, existsSync } from 'node:fs'
import path from 'node:path'
import { describe, expect, it } from 'vitest'
import { loadContractRun } from '@/data/contract/contractSample'
import { loadSampleRun } from '@/data/sample/sampleShift'
import { activeQueue, project, resolvedHistory, type StaffAction } from '@/domain/projection'
import { tableKey } from '@/domain/events'
import { buildTimeline } from '@/domain/timeline'

const contract = loadContractRun()
const sample = loadSampleRun()

function table(run: typeof contract, atMs: number, id: string, actions: StaffAction[] = []) {
  const p = project(run.timeline, atMs, actions)
  return { p, t: p.tables.get(tableKey(run.runId, run.cameraId, id)) }
}

describe('contract sample fixture', () => {
  it('is a byte-for-byte copy of the producer file when the checkout is present', () => {
    const original = path.resolve(import.meta.dirname, '../../../../unoccupied_tables/handoff/sample_table_events.jsonl')
    const copy = path.resolve(import.meta.dirname, '../../src/data/fixtures/contract_sample_table_events.jsonl')
    if (!existsSync(original)) return
    expect(readFileSync(copy)).toEqual(readFileSync(original))
  })

  it('preserves identities and values', () => {
    expect(contract.runId).toBe('demo1')
    expect(contract.cameraId).toBe('hall')
    expect(contract.timeline.events).toHaveLength(11)
    const opened = contract.timeline.events.find((e) => e.type === 'cleaning_opened')!
    expect(opened).toMatchObject({
      event_id: 'c_T04_76000_d9e4a33635',
      incident_id: 'inc_T04_76000_d086020f',
      duration_ms: 60000,
      ts_ms: 76000,
      source: 'table_pipeline',
      schema_version: '1.0',
    })
  })

  // Regression checks for the supplied fixture only (FRONTEND_BRIEF P0.7).
  it('T04 is dirty at 31,000 ms', () => {
    expect(table(contract, 31_000, 'T04').t?.state).toBe('dirty')
    expect(table(contract, 30_999, 'T04').t?.state).toBe('occupied')
  })

  it('opens exactly one incident at 76,000 ms, none at 75,999 ms', () => {
    expect(project(contract.timeline, 75_999).incidents).toHaveLength(0)
    const at = project(contract.timeline, 76_000)
    expect(at.incidents).toHaveLength(1)
    expect(at.incidents[0]).toMatchObject({ tableId: 'T04', status: 'open', openedAtMs: 76_000, reportedOpenDurationMs: 60_000 })
  })

  it('is still active at 118,999 ms and resolved at 119,000 ms with both events applied', () => {
    expect(activeQueue(project(contract.timeline, 118_999).incidents)).toHaveLength(1)
    const { p, t } = table(contract, 119_000, 'T04')
    expect(activeQueue(p.incidents)).toHaveLength(0)
    expect(p.incidents[0]).toMatchObject({ status: 'resolved', resolvedAtMs: 119_000, reportedResolvedDurationMs: 98_000 })
    expect(t?.state).toBe('clear')
    expect(p.appliedCount).toBe(11)
  })

  it('T02 is unknown at 60,000 ms and clear at 68,000 ms', () => {
    expect(table(contract, 60_000, 'T02').t?.state).toBe('unknown')
    expect(table(contract, 67_999, 'T02').t?.state).toBe('unknown')
    expect(table(contract, 68_000, 'T02').t?.state).toBe('clear')
  })

  it('keeps producer durations in their own meaning without a false mismatch (Stage 8B)', () => {
    // cleaning_opened.duration_ms is observed dirty time counted from the guests' departure,
    // which the producer backdates before its dirty decision; it is not "opened - dirty state".
    const p = project(contract.timeline, 119_000)
    expect(p.diagnostics.map((d) => d.code)).toEqual([])
    expect(p.incidents[0]!.hasDiagnostics).toBe(false)
    expect(p.incidents[0]!.reportedOpenDurationMs).toBe(60_000)
    expect(p.incidents[0]!.reportedResolvedDurationMs).toBe(98_000)
  })
})

describe('synthetic sample scenario', () => {
  const t04 = (atMs: number, actions: StaffAction[] = []) =>
    project(sample.timeline, atMs, actions).incidents.find((i) => i.tableId === 'T04')

  it('opens at 35,000 ms and resolves at 50,000 ms', () => {
    expect(t04(34_999)).toBeUndefined()
    expect(t04(35_000)?.status).toBe('open')
    expect(t04(49_999)?.status).toBe('open')
    expect(t04(50_000)?.status).toBe('resolved')
  })

  it('guests leave T04 at 5 s', () => {
    expect(table(sample, 4_999, 'T04').t?.state).toBe('occupied')
    expect(table(sample, 5_000, 'T04').t?.state).toBe('dirty')
  })

  it('has no duration diagnostics (synthetic data is self-consistent)', () => {
    expect(project(sample.timeline, 60_000).diagnostics).toEqual([])
  })

  it('applies acknowledgements only on the timeline and undoes them when seeking back', () => {
    const key = t04(35_000)!.key
    const actions: StaffAction[] = [{ incidentKey: key, kind: 'acknowledge', atMs: 40_000, seq: 1 }]
    expect(t04(39_999, actions)?.status).toBe('open')
    expect(t04(40_000, actions)?.status).toBe('acknowledged')
    expect(t04(49_999, actions)?.status).toBe('acknowledged')
    // Acknowledgement never closes the incident; only the resolution event does.
    expect(t04(50_000, actions)?.status).toBe('resolved')
  })

  it('still-in-use moves to review; a later acknowledgement takes it back', () => {
    const key = t04(35_000)!.key
    const actions: StaffAction[] = [
      { incidentKey: key, kind: 'still_in_use', atMs: 36_000, seq: 1 },
      { incidentKey: key, kind: 'acknowledge', atMs: 38_000, seq: 2 },
    ]
    expect(t04(37_000, actions)?.status).toBe('review')
    expect(t04(38_000, actions)?.status).toBe('acknowledged')
  })

  it('ends the request on review_needed from the producer (Stage 8B)', () => {
    const t06 = project(sample.timeline, 20_000).incidents.find((i) => i.tableId === 'T06')
    expect(t06?.status).toBe('reoccupied')
    expect(t06?.reviewSource).toBe('review_needed')
    expect(t06?.endedAtMs).toBe(20_000)
    expect(t06?.verification).toBe('reoccupied')
    // Before the review it was an open request.
    expect(project(sample.timeline, 19_999).incidents.find((i) => i.tableId === 'T06')?.status).toBe('open')
  })

  it('orders the active queue oldest unclaimed first and moves ended requests to history', () => {
    const at = project(sample.timeline, 36_000)
    const t04Key = at.incidents.find((i) => i.tableId === 'T04')!.key
    const incidents = project(sample.timeline, 36_000, [{ incidentKey: t04Key, kind: 'acknowledge', atMs: 36_000, seq: 1 }]).incidents
    expect(activeQueue(incidents).map((i) => `${i.tableId}:${i.status}`)).toEqual(['T04:acknowledged'])
    expect(resolvedHistory(incidents).map((i) => `${i.tableId}:${i.status}`)).toEqual(['T09:resolved', 'T06:reoccupied'])
  })

  it('is deterministic across repeated seeks and identical inputs', () => {
    const times = [50_000, 0, 35_000, 34_999, 60_000, 35_000]
    const snapshots = times.map((t) => JSON.stringify(project(sample.timeline, t).incidents))
    expect(snapshots[2]).toBe(snapshots[5])
  })
})

describe('timeline ordering and deduplication', () => {
  it('sorts by (ts_ms, event_id) and drops (run_id, event_id) duplicates', () => {
    const events = [...contract.timeline.events].reverse()
    const doubled = buildTimeline([...events, ...events])
    expect(doubled.events.map((e) => e.event_id)).toEqual(contract.timeline.events.map((e) => e.event_id))
    expect(doubled.duplicatesDropped).toBe(11)
    expect(doubled.diagnostics).toEqual([])
    const at119 = doubled.events.filter((e) => e.ts_ms === 119_000).map((e) => e.event_id)
    expect(at119).toEqual(['c_T04_119000_9e37072bf1', 't_T04_119000_96ddb08b67'])
  })

  it('flags a duplicate key with different content', () => {
    const first = contract.timeline.events[0]!
    const changed = { ...first, confidence: 0.5 }
    const tl = buildTimeline([first, changed])
    expect(tl.events).toHaveLength(1)
    expect(tl.diagnostics[0]?.code).toBe('duplicate_conflict')
  })
})
