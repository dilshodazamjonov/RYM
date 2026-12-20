/**
 * Stage 8B: the browser projection follows the same cleaning rules as the backend.
 * Inputs are SYNTHETIC: the two producer fixtures in tests/fixtures/stage8b (Otabek's state
 * machine on scripted observations; contract 1.1 and the pre-1.1 e128e89 producer) and
 * hand-written lines below. Nothing here is camera inference.
 */
import { readFileSync } from 'node:fs'
import path from 'node:path'
import { describe, expect, it } from 'vitest'
import { cleaningSteps } from '@/components/app/cleaningSteps'
import { incidentLabel, statusTerm } from '@/components/app/status'
import { parseTablePipelineJsonl } from '@/domain/parse'
import { activeQueue, isEnded, project, resolvedHistory, type IncidentView, type StaffAction } from '@/domain/projection'
import { buildTimeline } from '@/domain/timeline'
import { workflowFromProjection } from '@/domain/workflow'

/** Stage 8B semantics with camera verification on (the 8B.1 MVP default is in stage8b1.test.ts). */
const CV = { cameraVerification: true }

const FIXTURES = path.resolve(import.meta.dirname, '../../../tests/fixtures/stage8b')

function fixture(name: string) {
  const text = readFileSync(path.join(FIXTURES, `${name}.jsonl`), 'utf8')
  return buildTimeline(parseTablePipelineJsonl(text, name))
}

function lines(records: Record<string, unknown>[]) {
  const text = records.map((r) => JSON.stringify({ run_id: 'syn_s8b', camera_id: 'G421', table_id: 'T03', ...r })).join('\n')
  return buildTimeline(parseTablePipelineJsonl(text, 'syn.jsonl'))
}

const BASE = [
  { event_id: 't0', ts_ms: 0, type: 'table_state', state: 'occupied', reason: 'guests_seated' },
  { event_id: 't65', ts_ms: 65_000, type: 'table_state', state: 'dirty', prev_state: 'occupied', reason: 'departure_with_items', departure_ms: 40_000 },
  { event_id: 'o100', ts_ms: 100_000, type: 'cleaning_opened', incident_id: 'inc', duration_ms: 60_000, dirty_since_ms: 40_000 },
]
const KEY = 'syn_s8b\u0000G421\u0000inc'
const act = (kind: StaffAction['kind'], atMs: number, seq: number): StaffAction => ({
  incidentKey: KEY,
  kind,
  atMs,
  seq,
  actor: 'staff-A',
  shared: true,
  graceMs: 30_000,
})
const one = (timeline: ReturnType<typeof lines>, atMs: number, actions: StaffAction[] = []): IncidentView =>
  project(timeline, atMs, actions, [], CV).incidents[0]!

describe('both producer versions give the same outcomes', () => {
  for (const name of ['syn_s8b_producer_v1_1', 'syn_s8b_producer_e128e89']) {
    it(name, () => {
      const p = project(fixture(name), 200_000, [], [], CV)
      const byTable = Object.fromEntries(p.incidents.map((i) => [i.tableId, i.status]))
      expect(byTable).toEqual({ T03: 'resolved', T04: 'dismissed', T05: 'reoccupied' })
      expect(p.incidents.filter((i) => i.resolvedAtMs !== null).map((i) => i.tableId)).toEqual(['T03'])
      const w = workflowFromProjection(p)
      expect(w.alertToReady.count).toBe(1)
      expect(w.monitoringDisabled).toBe(1)
      expect(w.reoccupied).toBe(1)
      expect(activeQueue(p.incidents)).toEqual([])
      expect(p.diagnostics.filter((d) => d.code === 'producer_duration_inconsistent')).toEqual([])
    })
  }

  it('contract 1.1 reports the departure and the first clear frame', () => {
    const t03 = project(fixture('syn_s8b_producer_v1_1'), 200_000, [], [], CV).incidents.find((i) => i.tableId === 'T03')!
    expect(t03.departureMs).not.toBeNull()
    expect(t03.dirtySinceMs! - t03.departureMs!).toBe(25_000)
    expect(t03.resolvedAtMs! - t03.clearSinceMs!).toBe(6_000)
  })
})

describe('monitoring switched off is never a cleaning', () => {
  const dismissed = lines([
    ...BASE,
    { event_id: 'd130', ts_ms: 130_000, type: 'cleaning_dismissed', incident_id: 'inc', duration_ms: 90_000, dirty_since_ms: 40_000, reason: 'dirty_monitoring_disabled' },
    { event_id: 't130', ts_ms: 130_000, type: 'table_state', state: 'clear', prev_state: 'dirty', reason: 'dirty_monitoring_disabled' },
  ])
  const legacy = lines([
    ...BASE,
    { event_id: 'r130', ts_ms: 130_000, type: 'cleaning_resolved', incident_id: 'inc', duration_ms: 90_000, reason: 'dirty_disabled_by_system' },
  ])

  for (const [name, timeline] of [['contract 1.1', dismissed], ['legacy', legacy]] as const) {
    it(`${name}: dismissed, not verified, manual completion kept`, () => {
      const i = one(timeline, 140_000, [act('acknowledge', 105_000, 1), act('staff_completed', 120_000, 2)])
      expect(i.status).toBe('dismissed')
      expect(i.resolvedAtMs).toBeNull()
      expect(i.dismissedAtMs).toBe(130_000)
      expect(i.verification).toBe('monitoring_disabled')
      expect(i.completedAtMs).toBe(120_000)
      expect(statusTerm(i.status)).toBe('Monitoring disabled')
      expect(incidentLabel(i)).not.toMatch(/clear/i)
      expect(cleaningSteps(i, 140_000).at(-1)?.state).not.toBe('done')
      const w = workflowFromProjection(project(timeline, 140_000, [act('acknowledge', 105_000, 1), act('staff_completed', 120_000, 2)], [], CV))
      expect(w.completions.cameraVerifiedAfterStaff).toBe(0)
      expect(w.completions.staffOnlyUnverified).toBe(1)
      expect(w.alertToReady.count).toBe(0)
      expect(w.dirtyToReady.count).toBe(0)
    })
  }

  it('an action after the switch-off does nothing', () => {
    const i = one(dismissed, 140_000, [act('acknowledge', 131_000, 1)])
    expect(i.acknowledgedAtMs).toBeNull()
    expect(i.history.map((h) => h.kind)).toEqual(['opened', 'dismissed'])
  })
})

describe('reoccupation before clearing', () => {
  const timeline = lines([
    ...BASE,
    { event_id: 't120', ts_ms: 120_000, type: 'table_state', state: 'occupied', prev_state: 'dirty', reason: 'reoccupied_before_clearing' },
    { event_id: 'v120', ts_ms: 120_000, type: 'review_needed', incident_id: 'inc', duration_ms: 80_000, reason: 'reoccupied_before_clearing' },
  ])

  it('ends the assignment, refuses later actions and keeps a review record', () => {
    const actions = [act('acknowledge', 105_000, 1), act('staff_completed', 125_000, 2)]
    const i = one(timeline, 140_000, actions)
    expect(i.status).toBe('reoccupied')
    expect(isEnded(i.status)).toBe(true)
    expect(i.completedAtMs).toBeNull() // the completion after the end is ignored
    expect(i.acknowledgedAtMs).toBe(105_000) // the earlier claim stays in the audit trail
    expect(statusTerm(i.status)).toBe('Needs review')
    expect(resolvedHistory(project(timeline, 140_000, actions, [], CV).incidents)).toHaveLength(1)
    expect(workflowFromProjection(project(timeline, 140_000, actions, [], CV)).requiringReview).toBe(1)
  })

  it('is an open request again after seeking back', () => {
    expect(one(timeline, 119_999).status).toBe('open')
    expect(one(timeline, 120_000).status).toBe('reoccupied')
    expect(one(timeline, 110_000, [act('acknowledge', 105_000, 1)]).status).toBe('acknowledged')
  })
})

describe('camera dropout and duplicates', () => {
  it('a dropout inside the dirty episode does not restart it and is counted as unobserved', () => {
    const timeline = lines([
      ...BASE.slice(0, 2),
      { event_id: 'u80', ts_ms: 80_000, type: 'table_state', state: 'unknown', prev_state: 'dirty', reason: 'camera_dropout' },
      { event_id: 'd92', ts_ms: 92_000, type: 'table_state', state: 'dirty', prev_state: 'unknown', reason: 'visibility_restored' },
      BASE[2]!,
      { event_id: 'u110', ts_ms: 110_000, type: 'table_state', state: 'unknown', prev_state: 'dirty', reason: 'occlusion' },
      { event_id: 'd118', ts_ms: 118_000, type: 'table_state', state: 'dirty', prev_state: 'unknown', reason: 'visibility_restored' },
      { event_id: 'r150', ts_ms: 150_000, type: 'cleaning_resolved', incident_id: 'inc', duration_ms: 104_000, reason: 'sustained_clear_verified' },
    ])
    const i = one(timeline, 160_000)
    expect(i.dirtySinceMs).toBe(65_000)
    expect(i.departureMs).toBe(40_000)
    expect(i.unobservedMs).toBe(20_000)
    expect(i.status).toBe('resolved')
  })

  it('one alert per incident; outcomes after the end are diagnosed and ignored', () => {
    const timeline = lines([
      ...BASE,
      { event_id: 'o101', ts_ms: 101_000, type: 'cleaning_opened', incident_id: 'inc', duration_ms: 61_000 },
      { event_id: 'd130', ts_ms: 130_000, type: 'cleaning_dismissed', incident_id: 'inc', duration_ms: 90_000, reason: 'dirty_monitoring_disabled' },
      { event_id: 'r140', ts_ms: 140_000, type: 'cleaning_resolved', incident_id: 'inc', duration_ms: 1 },
    ])
    const p = project(timeline, 160_000, [], [], CV)
    expect(p.incidents).toHaveLength(1)
    expect(p.incidents[0]!.status).toBe('dismissed')
    expect(p.incidents[0]!.openedAtMs).toBe(100_000)
    expect(p.diagnostics.map((d) => d.code)).toEqual(['repeated_opening', 'event_after_end'])
  })
})

describe('contract 1.1 validation in the browser', () => {
  it('rejects timing fields later than ts_ms and departure_ms on a non-dirty state', () => {
    expect(() => lines([{ event_id: 'x', ts_ms: 1_000, type: 'table_state', state: 'dirty', departure_ms: 2_000 }])).toThrow(/not be later/)
    expect(() => lines([{ event_id: 'x', ts_ms: 1_000, type: 'table_state', state: 'clear', departure_ms: 500 }])).toThrow(/only allowed on a dirty/)
  })

  it('maps every status to one business term', () => {
    expect(
      (
        ['open', 'acknowledged', 'completed', 'repeat', 'awaiting_verification', 'resolved', 'verify_review', 'review', 'reoccupied', 'unconfirmed', 'dismissed'] as const
      ).map(statusTerm),
    ).toEqual([
      'Needs cleaning',
      'In progress',
      'Completed',
      'Completed',
      'Awaiting verification',
      'Cleared',
      'Needs review',
      'Needs review',
      'Needs review',
      'Needs review',
      'Monitoring disabled',
    ])
  })
})

describe('only sustained_clear_verified is a camera confirmation', () => {
  for (const reason of [undefined, 'synthetic_clear_verified']) {
    it(`reason ${reason ?? '(none)'} closes the request without confirmation`, () => {
      const timeline = lines([
        ...BASE,
        { event_id: 'r150', ts_ms: 150_000, type: 'cleaning_resolved', incident_id: 'inc', duration_ms: 104_000, ...(reason ? { reason } : {}) },
      ])
      const actions = [act('acknowledge', 105_000, 1), act('staff_completed', 140_000, 2)]
      const i = one(timeline, 160_000, actions)
      expect(i.status).toBe('unconfirmed')
      expect(i.resolvedAtMs).toBeNull()
      expect(i.verification).toBe('not_confirmed')
      expect(i.completedAtMs).toBe(140_000) // manual completion kept, unverified
      expect(statusTerm(i.status)).toBe('Needs review')
      const w = workflowFromProjection(project(timeline, 160_000, actions, [], CV))
      expect(w.completions.cameraVerifiedAfterStaff).toBe(0)
      expect(w.unconfirmed).toBe(1)
      expect(w.alertToReady.count).toBe(0)
    })
  }
})

describe('turnaround figures come only from producer evidence', () => {
  it('contract 1.1 fixture: seated 35 s, uncleared 1m 50s, turnaround 1m 56s', () => {
    const p = project(fixture('syn_s8b_producer_v1_1'), 200_000, [], [], CV)
    const t03 = p.incidents.find((i) => i.tableId === 'T03')!
    expect([t03.arrivalMs, t03.departureMs, t03.occupancyMs, t03.dirtyDurationMs, t03.turnaroundMs]).toEqual([6_000, 41_000, 35_000, 110_000, 116_000])
    for (const t of ['T04', 'T05']) {
      const i = p.incidents.find((x) => x.tableId === t)!
      expect([i.dirtyDurationMs, i.turnaroundMs]).toEqual([null, null])
    }
    const w = workflowFromProjection(p)
    expect([w.occupancyDuration.count, w.dirtyDuration.count, w.turnaround.count]).toEqual([3, 1, 1])
  })

  it('pre-1.1 output has no producer instants, so nothing is invented', () => {
    const t03 = project(fixture('syn_s8b_producer_e128e89'), 200_000, [], [], CV).incidents.find((i) => i.tableId === 'T03')!
    expect([t03.occupancyMs, t03.dirtyDurationMs, t03.turnaroundMs]).toEqual([null, null, null])
  })
})

describe('provenance classes', () => {
  it('labels camera results, scripted demos and synthetic data apart', async () => {
    const { provenanceOf, PROVENANCE_LABEL } = await import('@/components/app/scope')
    const run = (runId: string) => ({ runId }) as never
    expect(provenanceOf('api', run('tbl8b_g421_cal_1650_v11'))).toBe('recorded')
    expect(provenanceOf('api', run('s4c_main_D_botsort_R'))).toBe('recorded')
    expect(provenanceOf('api', run('demo1'))).toBe('scripted')
    expect(provenanceOf('sample', null)).toBe('scripted')
    expect(provenanceOf('api', run('syn_s8b_producer_v1_1'))).toBe('synthetic')
    expect(Object.values(PROVENANCE_LABEL)).toEqual(['Camera recording', 'Scripted', 'Synthetic test data'])
  })
})
