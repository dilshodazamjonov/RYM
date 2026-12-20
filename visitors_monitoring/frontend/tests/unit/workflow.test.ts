/**
 * Stage 7 cleaning workflow in the replay projection: "Mark as cleaned", camera verification
 * after a grace period, review, unavailable coverage, rewind and the Manager figures.
 * Uses Otabek's contract sample (T04: occupied 2 s, dirty 31 s, alert 76 s, clear 119 s) and a
 * clearly labelled SYNTHETIC timeline for a camera dropout.
 */
import { describe, expect, it } from 'vitest'
import { cleaningSteps } from '@/components/app/cleaningSteps'
import { loadContractRun } from '@/data/contract/contractSample'
import { parseTablePipelineJsonl } from '@/domain/parse'
import { activeQueue, project, verificationAt, type StaffAction } from '@/domain/projection'
import { buildTimeline } from '@/domain/timeline'
import { stats, workflowFromProjection } from '@/domain/workflow'

/** Stage 8B.1: these are the camera-verification rules (MVP default tested in stage8b1.test.ts). */
const CV = { cameraVerification: true }

const contract = loadContractRun()
const INC = contract.timeline.events.find((e) => e.type === 'cleaning_opened')!
const KEY = `${contract.runId}\u0000${contract.cameraId}\u0000inc_T04_76000_d086020f`

function act(kind: StaffAction['kind'], atMs: number, seq: number, extra: Partial<StaffAction> = {}): StaffAction {
  return { incidentKey: KEY, kind, atMs, seq, actor: 'staff-A', shared: true, ...extra }
}

const claimAndComplete = [act('acknowledge', 80_000, 1), act('staff_completed', 85_000, 2, { graceMs: 30_000 })]
const t04 = (atMs: number, actions: StaffAction[] = claimAndComplete) => project(contract.timeline, atMs, actions, [], CV).incidents[0]!

describe('Mark as cleaned on the contract sample', () => {
  it('keys the incident the way the projection does', () => {
    expect(INC.type === 'cleaning_opened' && INC.incident_id).toBe('inc_T04_76000_d086020f')
    expect(t04(76_000, []).key).toBe(KEY)
  })

  it('closes the assignment at once and waits for the camera', () => {
    expect(t04(84_999).status).toBe('acknowledged')
    const done = t04(85_000)
    expect(done.status).toBe('awaiting_verification')
    expect(done.completedBy).toBe('staff-A')
    expect(done.verification).toBe('pending')
    expect(done.verificationDueAtMs).toBe(115_000)
  })

  it('raises a review when the camera still reports dirty after the grace period', () => {
    expect(t04(114_999).status).toBe('awaiting_verification')
    const review = t04(115_000)
    expect(review.status).toBe('verify_review')
    expect(review.history.map((h) => h.kind)).toContain('verification_review')
    expect(activeQueue([review])[0]).toBe(review)
  })

  it('verifies on the camera resolution and keeps the review time', () => {
    const end = t04(119_000)
    expect(end.status).toBe('resolved')
    expect(end.verification).toBe('verified')
    expect(end.reviewSinceMs).toBe(115_000)
  })

  it('verifies within the grace period without a review', () => {
    const end = t04(119_000, [act('acknowledge', 80_000, 1), act('staff_completed', 95_000, 2, { graceMs: 30_000 })])
    expect(end.verification).toBe('verified')
    expect(end.reviewSinceMs).toBeNull()
  })

  it('rewinding hides the completion again', () => {
    expect(t04(82_000).status).toBe('acknowledged')
    expect(t04(82_000).completedAtMs).toBeNull()
  })

  it('ignores a completion without a claim, a second completion and actions after it', () => {
    expect(t04(90_000, [act('staff_completed', 85_000, 1)]).status).toBe('open')
    const twice = t04(90_000, [...claimAndComplete, act('staff_completed', 88_000, 3), act('still_in_use', 89_000, 4)])
    expect(twice.completedAtMs).toBe(85_000)
    expect(twice.status).toBe('awaiting_verification')
  })

  it('a camera resolution before any completion closes the task by itself', () => {
    const end = t04(119_000, [act('acknowledge', 80_000, 1)])
    expect(end.verification).toBe('camera_only')
    const late = t04(120_000, [act('acknowledge', 80_000, 1), act('staff_completed', 119_500, 2)])
    expect(late.completedAtMs).toBeNull() // after the resolution: never applied
  })

  it('steps show both sources separately', () => {
    const steps = cleaningSteps(t04(100_000), 100_000, 'staff-A')
    expect(steps.map((s) => [s.key, s.state])).toEqual([
      ['occupied', 'done'],
      ['dirty', 'done'],
      ['alert', 'done'],
      ['assigned', 'done'],
      ['completed', 'done'],
      ['verified', 'current'],
    ])
    expect(steps[0]!.detail).toBe('00:02')
    expect(steps[1]!.detail).toBe('00:31')
    expect(steps[4]!.detail).toContain('staff-A (you)')
  })
})

describe('verification when the camera cannot see the table (SYNTHETIC)', () => {
  const lines = [
    { event_id: 'syn1', ts_ms: 1000, type: 'table_state', state: 'occupied' },
    { event_id: 'syn2', ts_ms: 10_000, type: 'table_state', state: 'dirty' },
    { event_id: 'syn3', ts_ms: 40_000, type: 'cleaning_opened', incident_id: 'syn_inc', duration_ms: 30_000 },
    { event_id: 'syn4', ts_ms: 88_000, type: 'table_state', state: 'unknown', reason: 'camera_dropout' },
  ]
  const jsonl = lines.map((l) => JSON.stringify({ run_id: 'syn_s7', camera_id: 'hall', table_id: 'T09', ...l })).join('\n')
  const timeline = buildTimeline(parseTablePipelineJsonl(jsonl, 'syn_s7.jsonl'))
  const key = 'syn_s7\u0000hall\u0000syn_inc'
  const actions: StaffAction[] = [
    { incidentKey: key, kind: 'acknowledge', atMs: 50_000, seq: 1 },
    { incidentKey: key, kind: 'staff_completed', atMs: 90_000, seq: 2 },
  ]

  it('keeps the manual completion and never raises a review', () => {
    const i = project(timeline, 500_000, actions, [], CV).incidents[0]!
    expect(i.status).toBe('awaiting_verification')
    expect(i.verification).toBe('unavailable')
    expect(i.verificationGraceMs).toBe(30_000) // browser default when no API stored one
  })

  it('pure rule matches the backend matrix', () => {
    const base = { completedAtMs: 85_000, verificationGraceMs: 30_000, resolvedAtMs: null }
    expect(verificationAt(base, 'dirty', 114_999).verification).toBe('pending')
    expect(verificationAt(base, 'occupied', 115_000).verification).toBe('review_required')
    expect(verificationAt(base, null, 200_000).verification).toBe('unavailable')
    expect(verificationAt(base, 'clear', 200_000).verification).toBe('pending')
    expect(verificationAt({ ...base, resolvedAtMs: 100_000 }, 'clear', 100_000)).toEqual({ verification: 'verified', dueAtMs: 115_000, reviewSinceMs: null })
  })
})

describe('Manager workflow figures', () => {
  it('reports measured intervals and the completion split', () => {
    const at100 = workflowFromProjection(project(contract.timeline, 100_000, claimAndComplete, [], CV))
    expect(at100.outstanding).toBe(0)
    expect(at100.awaitingVerification).toBe(1)
    expect(at100.alertToClaim.medianMs).toBe(4_000)
    expect(at100.assignmentToCompletion.medianMs).toBe(5_000)
    expect(at100.completions.staffOnlyUnverified).toBe(1)

    const end = workflowFromProjection(project(contract.timeline, 119_000, claimAndComplete, [], CV))
    expect(end.completions).toEqual({ staffCompleted: 1, cameraVerifiedAfterStaff: 1, staffOnlyUnverified: 0, cameraOnly: 0 })
    expect(end.completionToVerification.medianMs).toBe(34_000)
    expect(end.dirtyToReady.medianMs).toBe(88_000)

    const unclaimed = workflowFromProjection(project(contract.timeline, 90_000, [], [], CV))
    expect(unclaimed.outstanding).toBe(1)
    expect(unclaimed.unassigned).toBe(1)
    expect(unclaimed.alertToClaim.count).toBe(0)
  })

  it('stats use the median of completed values only', () => {
    expect(stats([])).toEqual({ count: 0, medianMs: null, meanMs: null })
    expect(stats([4, 1, 3, 2]).medianMs).toBe(2.5)
  })
})
