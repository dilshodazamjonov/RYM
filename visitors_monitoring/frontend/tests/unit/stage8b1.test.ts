/**
 * Stage 8B.1 MVP: the employee's "Mark as cleaned" closes the task in the browser projection,
 * exactly as in the API (camera verification off by default). The demo1 scenario uses Otabek's
 * contract sample (T04: dirty 31 s, alert 76 s, camera clear 119 s) with the scripted staff presses
 * from the 8B.1 brief (claim 80 s, completion 100 s). Every other timeline is SYNTHETIC.
 */
import { describe, expect, it } from 'vitest'
import { cleaningSteps } from '@/components/app/cleaningSteps'
import { buildMapTables } from '@/components/app/mapTables'
import { incidentLabel, staffClosedIncident, statusTerm, tableTone } from '@/components/app/status'
import { loadContractRun } from '@/data/contract/contractSample'
import { actionErrorMessage } from '@/data/api/staff'
import { ApiError } from '@/data/api/client'
import { tableKey } from '@/domain/events'
import { computeManagerMetrics } from '@/domain/metrics'
import { parseTablePipelineJsonl } from '@/domain/parse'
import { activeQueue, LOCAL_CAMERA_VERIFICATION, project, resolvedHistory, type StaffAction } from '@/domain/projection'
import { buildTimeline } from '@/domain/timeline'
import { workflowFromApi, workflowFromProjection } from '@/domain/workflow'

const demo1 = loadContractRun()
const KEY = `${demo1.runId}\u0000${demo1.cameraId}\u0000inc_T04_76000_d086020f`
const act = (kind: StaffAction['kind'], atMs: number, seq: number, actor = 'staff-A', key = KEY): StaffAction => ({
  incidentKey: key,
  kind,
  atMs,
  seq,
  actor,
  shared: true,
  graceMs: 30_000,
})
const SCRIPT = [act('acknowledge', 80_000, 1), act('staff_completed', 100_000, 2)]
const t04 = (atMs: number, actions: StaffAction[] = SCRIPT) => project(demo1.timeline, atMs, actions).incidents[0]!

describe('MVP default', () => {
  it('camera verification is off unless VITE_CAMERA_VERIFICATION=true', () => {
    expect(LOCAL_CAMERA_VERIFICATION).toBe(false)
    expect(t04(100_000).cameraVerification).toBe(false)
  })
})

describe('demo1: alert 76 s, claim 80 s, completion 100 s', () => {
  it('closes the task at once with the exact figures', () => {
    const i = t04(100_000)
    expect(i.status).toBe('completed')
    expect(statusTerm(i.status)).toBe('Completed')
    expect(i.verification).toBe('not_required')
    expect(i.closedAtMs).toBe(100_000)
    expect(incidentLabel(i, 'staff-A')).toBe('Completed · marked cleaned by staff-A (you) at 01:40')
    const p = project(demo1.timeline, 100_000, SCRIPT)
    expect(activeQueue(p.incidents)).toHaveLength(0)
    expect(resolvedHistory(p.incidents).map((x) => x.status)).toEqual(['completed'])
    const w = workflowFromProjection(p)
    expect(w.cameraVerification).toBe(false)
    expect([w.outstanding, w.completed, w.closedByCamera, w.repeatAlerts]).toEqual([0, 1, 0, 0])
    expect(w.alertToClaim.meanMs).toBe(4_000)
    expect(w.assignmentToCompletion.meanMs).toBe(20_000)
    expect(w.alertToCompletion.meanMs).toBe(24_000)
    expect(w.byActor).toEqual([{ actorId: 'staff-A', actorVerified: false, completed: 1 }])
  })

  it('the camera resolution at 119 s neither duplicates nor overwrites the completion', () => {
    const i = t04(150_000)
    expect(i.status).toBe('completed')
    expect(i.resolvedAtMs).toBe(119_000) // the raw camera fact is kept
    expect(i.closedAtMs).toBe(100_000)
    const note = i.history.find((h) => h.atMs === 119_000)
    expect(note).toMatchObject({ kind: 'camera_note' })
    expect(note?.note).toMatch(/not needed/)
    expect(i.history.filter((h) => h.kind === 'completed')).toHaveLength(1)
    const w = workflowFromProjection(project(demo1.timeline, 150_000, SCRIPT))
    expect([w.completed, w.closedByCamera, w.alertToCompletion.count]).toEqual([1, 0, 1])
    // A second press is ignored: one completion per task.
    expect(t04(150_000, [...SCRIPT, act('staff_completed', 120_000, 3)]).completedAtMs).toBe(100_000)
  })

  it('rewinding restores the historical state', () => {
    expect(project(demo1.timeline, 70_000, SCRIPT).incidents).toHaveLength(0)
    expect(t04(79_999).status).toBe('open')
    expect(t04(80_000).status).toBe('acknowledged')
    expect(statusTerm(t04(90_000).status)).toBe('In progress')
    expect(t04(99_999).completedAtMs).toBeNull()
    expect(t04(100_000).status).toBe('completed')
  })

  it('shows five steps ending with the staff completion, no camera check', () => {
    const steps = cleaningSteps(t04(100_000), 100_000)
    expect(steps.map((s) => s.label)).toEqual(['Occupied', 'Needs cleaning', 'Alert', 'Assigned', 'Completed'])
    expect(steps.at(-1)).toMatchObject({ state: 'done', source: 'Staff' })
  })

  it('the map shows the table as marked cleaned while the camera still sees it dirty', () => {
    const p = project(demo1.timeline, 110_000, SCRIPT)
    const view = p.tables.get(tableKey(demo1.runId, demo1.cameraId, 'T04'))
    expect(view?.state).toBe('dirty')
    const closed = staffClosedIncident(p.incidents, view, 'T04')
    expect(closed?.status).toBe('completed')
    expect(tableTone(view, undefined, closed)).toBe('free')
    expect(buildMapTables(demo1, p).find((t) => t.tableId === 'T04')?.label).toBe('Marked cleaned')
  })

  it('the Manager time to clear is the staff completion', () => {
    expect(computeManagerMetrics(demo1, project(demo1.timeline, 150_000, SCRIPT)).timeToClear).toMatchObject({ status: 'value', value: '24s' })
  })
})

function lines(records: Record<string, unknown>[]) {
  const text = records.map((r) => JSON.stringify({ run_id: 'syn_s8b1', camera_id: 'G421', table_id: 'T03', ...r })).join('\n')
  return buildTimeline(parseTablePipelineJsonl(text, 'syn.jsonl'))
}
const SYN = (id: string) => `syn_s8b1\u0000G421\u0000${id}`
const OPEN = [
  { event_id: 't2', ts_ms: 2_000, type: 'table_state', state: 'occupied' },
  { event_id: 't31', ts_ms: 31_000, type: 'table_state', state: 'dirty', prev_state: 'occupied' },
  { event_id: 'o76', ts_ms: 76_000, type: 'cleaning_opened', incident_id: 'a', duration_ms: 45_000 },
]
const DONE_A = [act('acknowledge', 80_000, 1, 'staff-A', SYN('a')), act('staff_completed', 100_000, 2, 'staff-A', SYN('a'))]

describe('completion without, or despite, camera evidence (SYNTHETIC)', () => {
  it('no camera resolution ever arrives', () => {
    const i = project(lines(OPEN), 600_000, DONE_A).incidents[0]!
    expect(i.status).toBe('completed')
    expect(i.endedAtMs).toBeNull()
  })

  it('camera visibility is lost before the completion', () => {
    const timeline = lines([...OPEN, { event_id: 't90', ts_ms: 90_000, type: 'table_state', state: 'unknown', reason: 'camera_dropout' }])
    const before = project(timeline, 95_000, DONE_A).incidents[0]!
    expect(before.cameraUnavailable).toBe(true)
    const after = project(timeline, 300_000, DONE_A).incidents[0]!
    expect(after.status).toBe('completed')
    expect(after.cameraUnavailable).toBe(false)
  })

  for (const late of [
    { event_id: 'r140', ts_ms: 140_000, type: 'review_needed', incident_id: 'a', reason: 'reoccupied_before_clearing' },
    { event_id: 'd140', ts_ms: 140_000, type: 'cleaning_dismissed', incident_id: 'a', duration_ms: 64_000, reason: 'dirty_monitoring_disabled' },
  ]) {
    it(`a later ${late.type} never reopens the completed task`, () => {
      const i = project(lines([...OPEN, late]), 200_000, DONE_A).incidents[0]!
      expect(i.status).toBe('completed')
      expect(i.history.find((h) => h.atMs === 140_000)?.kind).toBe('camera_note')
      const w = workflowFromProjection(project(lines([...OPEN, late]), 200_000, DONE_A))
      expect([w.completed, w.requiringReview, w.monitoringDisabled]).toEqual([1, 0, 0])
    })
  }

  it('reoccupation and monitoring disabled before the completion still end the request', () => {
    const reoccupied = lines([...OPEN, { event_id: 'r95', ts_ms: 95_000, type: 'review_needed', incident_id: 'a', reason: 'reoccupied_before_clearing' }])
    const r = project(reoccupied, 120_000, DONE_A).incidents[0]!
    expect([r.status, r.completedAtMs]).toEqual(['reoccupied', null])
    expect(statusTerm(r.status)).toBe('Needs review')
    const off = lines([...OPEN, { event_id: 'd95', ts_ms: 95_000, type: 'cleaning_dismissed', incident_id: 'a', duration_ms: 64_000, reason: 'dirty_monitoring_disabled' }])
    const d = project(off, 120_000, DONE_A).incidents[0]!
    expect([d.status, d.completedAtMs]).toEqual(['dismissed', null])
  })

  it('still in use keeps the request open', () => {
    const i = project(lines(OPEN), 90_000, [act('still_in_use', 78_000, 1, 'staff-B', SYN('a'))]).incidents[0]!
    expect(i.status).toBe('review')
    expect(statusTerm(i.status)).toBe('Needs review')
    expect(activeQueue([i])).toHaveLength(1)
  })
})

describe('the same dirty episode vs a new visit (SYNTHETIC)', () => {
  const repeat = lines([
    ...OPEN,
    { event_id: 't105', ts_ms: 105_000, type: 'table_state', state: 'unknown', reason: 'camera_dropout' },
    { event_id: 't110', ts_ms: 110_000, type: 'table_state', state: 'dirty' },
    { event_id: 'o170', ts_ms: 170_000, type: 'cleaning_opened', incident_id: 'b', duration_ms: 60_000 },
  ])
  const newVisit = lines([
    ...OPEN,
    { event_id: 'c119', ts_ms: 119_000, type: 'cleaning_resolved', incident_id: 'a', duration_ms: 88_000, reason: 'sustained_clear_verified' },
    { event_id: 't119', ts_ms: 119_000, type: 'table_state', state: 'clear' },
    { event_id: 't130', ts_ms: 130_000, type: 'table_state', state: 'occupied' },
    { event_id: 't200', ts_ms: 200_000, type: 'table_state', state: 'dirty' },
    { event_id: 'o260', ts_ms: 260_000, type: 'cleaning_opened', incident_id: 'b', duration_ms: 60_000 },
  ])

  it('a repeat alert does not reopen the task and accepts no actions', () => {
    const p = project(repeat, 200_000, [...DONE_A, act('acknowledge', 175_000, 3, 'staff-B', SYN('b'))])
    const b = p.incidents.find((i) => i.incidentId === 'b')!
    expect(b.status).toBe('repeat')
    expect(b.repeatOf).toEqual({ incidentId: 'a', completedAtMs: 100_000, completedBy: 'staff-A' })
    expect(b.acknowledgedAtMs).toBeNull()
    expect(statusTerm(b.status)).toBe('Completed')
    expect(cleaningSteps(b, 200_000).map((s) => s.state)).not.toContain('current')
    expect(activeQueue(p.incidents)).toHaveLength(0)
    const w = workflowFromProjection(p)
    expect([w.outstanding, w.completed, w.repeatAlerts, w.alertsOpened]).toEqual([0, 1, 1, 1])
  })

  it('a new occupancy and departure makes a new request', () => {
    const p = project(newVisit, 270_000, DONE_A)
    const b = p.incidents.find((i) => i.incidentId === 'b')!
    expect([b.status, b.repeatOf]).toEqual(['open', null])
    const done = project(newVisit, 300_000, [...DONE_A, act('acknowledge', 265_000, 3, 'staff-B', SYN('b')), act('staff_completed', 290_000, 4, 'staff-B', SYN('b'))])
    const w = workflowFromProjection(done)
    expect([w.outstanding, w.completed]).toEqual([0, 2])
    expect(w.alertToCompletion.meanMs).toBe((24_000 + 30_000) / 2)
    expect(w.byActor.map((a) => [a.actorId, a.completed])).toEqual([
      ['staff-A', 1],
      ['staff-B', 1],
    ])
  })
})

describe('API summary and refusals', () => {
  it('maps the 8B.1 summary and keeps missing measurements unavailable', () => {
    const none = { count: 0, median_ms: null, mean_ms: null }
    const w = workflowFromApi({
      as_of_ms: 100_000,
      camera_verification_enabled: false,
      verification_grace_ms: 30_000,
      alerts_opened: 1,
      outstanding: 0,
      completed: 1,
      closed_by_camera: 0,
      repeat_alerts: 0,
      unassigned: 0,
      assigned: 0,
      awaiting_verification: 0,
      requiring_review: 0,
      verification_unavailable: 0,
      completions: { staff_completed: 1, camera_verified_after_staff: 0, staff_only_unverified: 1, camera_only: 0 },
      alert_to_claim: { count: 1, median_ms: 4_000, mean_ms: 4_000 },
      assignment_to_completion: { count: 1, median_ms: 20_000, mean_ms: 20_000 },
      alert_to_completion: { count: 1, median_ms: 24_000, mean_ms: 24_000 },
      completion_to_verification: none,
      dirty_to_ready: none,
      completions_by_actor: [{ actor_id: 'staff-A', actor_verified: false, completed: 1 }],
    })
    expect(w.cameraVerification).toBe(false)
    expect([w.completed, w.alertToCompletion.meanMs, w.completionToVerification.meanMs]).toEqual([1, 24_000, null])
    expect(w.byActor).toEqual([{ actorId: 'staff-A', actorVerified: false, completed: 1 }])
  })

  it('explains a repeat alert and a duplicate completion', () => {
    const err = (reason: string, details: Record<string, unknown>) => Object.assign(new ApiError('http', 'refused', 409), { details: { reason, ...details } })
    expect(actionErrorMessage(err('repeat_alert', { actor_id: 'staff-A', completed_at_ms: 100_000 }))).toBe(
      'This table was already marked cleaned by staff-A at 01:40 and nobody sat down since. This alert repeats the same visit.',
    )
    expect(actionErrorMessage(err('already_completed', { actor_id: 'staff-A' }))).toBe('Already marked cleaned by staff-A. The task is closed.')
  })
})
