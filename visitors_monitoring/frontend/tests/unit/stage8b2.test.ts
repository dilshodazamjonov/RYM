/**
 * Stage 8B.2: the interactive cleaning demo's rules, without a browser.
 * The demo run is Otabek's scripted hall sample (demo1 / hall: guests leave 31 s, cleaning_opened
 * 76 s, camera clear 119 s); the staff presses at 80 s and 100 s are the brief's presenter cues.
 * The reoccupation and new-visit timelines are SYNTHETIC.
 */
import { beforeEach, describe, expect, it } from 'vitest'
import { staffConfirmed } from '@/components/app/tableFocus'
import { loadContractRun } from '@/data/contract/contractSample'
import {
  alertCrossed,
  closeNotice,
  DEMO,
  demoFocus,
  demoGuide,
  getFlow,
  needsCleaning,
  noticeKey,
  noticeSnapshot,
  pauseAt,
  pauseCrossed,
  raiseNotice,
  resetFlow,
  resetNotices,
  setFlow,
} from '@/demo/cleaningDemo'
import { parseTablePipelineJsonl } from '@/domain/parse'
import { project, type StaffAction } from '@/domain/projection'
import { buildTimeline } from '@/domain/timeline'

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
const CLAIM = [act('acknowledge', 80_000, 1)]
const SCRIPT = [...CLAIM, act('staff_completed', 100_000, 2)]
const focusAt = (ms: number, actions: StaffAction[] = [], cameraVerification = false) =>
  demoFocus(project(demo1.timeline, ms, actions, [], { cameraVerification }), demo1.runId, demo1.cameraId)

describe('the demo plays Otabek’s scripted hall run', () => {
  it('uses demo1 / hall, Table 04, and its own event times (45 s apart, not a minute)', () => {
    expect([demo1.runId, demo1.cameraId, DEMO.tableId]).toEqual([DEMO.runId, DEMO.cameraId, 'T04'])
    const f = focusAt(76_000)
    expect(f.incident?.openedAtMs).toBe(76_000)
    expect(f.table?.dirtySinceMs).toBe(31_000)
    expect(DEMO.startMs).toBeLessThan(31_000) // the viewer sees the guests leave
    expect(DEMO.speed).toBe(5)
  })
})

describe('the guide follows events and saved actions', () => {
  it('shows the guests, then the uncleared table, then the request', () => {
    expect(demoGuide(focusAt(26_000), 26_000, null, 'staff-A')).toMatchObject({ step: 'seated', title: 'Guests are seated at Table 04' })
    const left = demoGuide(focusAt(60_000), 60_000, null, 'staff-A')
    expect(left).toMatchObject({ step: 'left', title: 'The guests left · dishes remain', tone: 'check' })
    expect(left.detail).toContain('Vacant for 00:29')
    const alert = demoGuide(focusAt(77_000), 77_000, null, 'staff-A')
    expect(alert).toMatchObject({ step: 'alert', title: 'Table 04 needs cleaning', paused: null })
    expect(alert.detail).toBe('Raised 45s after the guests left (camera events at 00:31 and 01:16).')
    expect(alert.detail).not.toMatch(/minute/)
  })

  it('pauses for the claim, shows the assignee once saved, then pauses for the completion', () => {
    const cue = demoGuide(focusAt(80_000), 80_000, 'claim', 'staff-A')
    expect(cue).toMatchObject({ step: 'alert', paused: 'claim' })
    expect(cue.detail).toMatch(/^Paused: press “I’ll take it” on the task\./)
    const taken = demoGuide(focusAt(80_000, CLAIM), 80_000, null, 'staff-A')
    expect(taken).toMatchObject({ step: 'in_progress', title: 'In progress · staff-A (you)', tone: 'progress' })
    const second = demoGuide(focusAt(100_000, CLAIM), 100_000, 'completion', 'staff-A')
    expect(second).toMatchObject({ paused: 'completion' })
    expect(second.detail).toBe('Paused: press “Mark as cleaned” when the table is clean.')
    // Another browser in the same session is told who has the task.
    expect(demoGuide(focusAt(100_000, CLAIM), 100_000, 'completion', 'staff-B').detail).toContain('waiting for staff-A to press “Mark as cleaned”')
  })

  it('completes on the saved completion and stays completed through the camera’s 119 s note', () => {
    for (const ms of [100_000, 110_000, 119_000]) {
      const g = demoGuide(focusAt(ms, SCRIPT), ms, null, 'staff-A')
      expect(g).toMatchObject({ step: 'completed', title: 'Completed · Staff confirmed', tone: 'good' })
      expect(g.detail).toContain('Marked cleaned by staff-A (you) at 01:40')
    }
  })

  it('rewinds to the earlier state (actions after the playhead are hidden)', () => {
    expect(demoGuide(focusAt(90_000, SCRIPT), 90_000, null, 'staff-A').step).toBe('in_progress')
    expect(demoGuide(focusAt(78_000, SCRIPT), 78_000, null, 'staff-A').step).toBe('alert')
    expect(focusAt(70_000, SCRIPT).incident).toBeUndefined()
  })

  it('“Still in use” keeps the request open and the claim cue in force', () => {
    const f = focusAt(80_000, [act('still_in_use', 79_000, 1)])
    expect(needsCleaning(f.incident)).toBe(true)
    expect(demoGuide(f, 80_000, 'claim', 'staff-A')).toMatchObject({ step: 'review', paused: 'claim' })
  })

  it('with camera verification switched on, a completion waits for the camera', () => {
    const f = focusAt(110_000, SCRIPT, true)
    expect(f.incident?.status).toBe('awaiting_verification')
    expect(demoGuide(f, 110_000, null, 'staff-A')).toMatchObject({ step: 'awaiting', title: 'Marked cleaned · waiting for the camera' })
    expect(staffConfirmed(f.incident, f.table)).toBe(false) // the illustration keeps the dishes
  })
})

describe('forward playback only: the notification and the two presenter cues', () => {
  const open = focusAt(80_100).incident
  const taken = focusAt(100_100, CLAIM).incident
  const done = focusAt(100_100, SCRIPT).incident

  it('raises the alert when playback passes the cleaning_opened instant, never backwards', () => {
    expect(alertCrossed(75_999, 76_000, open)).toBe(true)
    expect(alertCrossed(76_000, 76_500, open)).toBe(false)
    expect(alertCrossed(80_000, 70_000, open)).toBe(false)
    expect(alertCrossed(70_000, 80_000, undefined)).toBe(false)
  })

  it('pauses for the claim only while the task needs cleaning, for the completion only while in progress', () => {
    expect(pauseCrossed(79_900, 80_100, open)).toBe('claim')
    expect(pauseCrossed(79_900, 80_100, focusAt(80_100, CLAIM).incident)).toBeNull()
    expect(pauseCrossed(99_900, 100_100, taken)).toBe('completion')
    expect(pauseCrossed(99_900, 100_100, done)).toBeNull()
    expect(pauseCrossed(99_900, 100_100, open)).toBeNull()
    expect(pauseCrossed(100_100, 99_900, taken)).toBeNull()
    // A long jump (e.g. a background tab) still stops at the first cue that applies.
    expect(pauseCrossed(70_000, 105_000, open)).toBe('claim')
    expect([pauseAt('claim'), pauseAt('completion')]).toEqual([80_000, 100_000])
  })
})

function lines(records: Record<string, unknown>[]) {
  const text = records.map((r) => JSON.stringify({ run_id: 'syn_s8b2', camera_id: 'hall', table_id: 'T04', ...r })).join('\n')
  return buildTimeline(parseTablePipelineJsonl(text, 'syn.jsonl'))
}
const BASE = [
  { event_id: 't2', ts_ms: 2_000, type: 'table_state', state: 'occupied' },
  { event_id: 't31', ts_ms: 31_000, type: 'table_state', state: 'dirty', prev_state: 'occupied' },
  { event_id: 'o76', ts_ms: 76_000, type: 'cleaning_opened', incident_id: 'inc', duration_ms: 45_000 },
]
const SYN = 'syn_s8b2\u0000hall\u0000inc'

describe('reoccupation before a claim (SYNTHETIC)', () => {
  const timeline = lines([
    ...BASE,
    { event_id: 't78', ts_ms: 78_000, type: 'table_state', state: 'occupied', prev_state: 'dirty', reason: 'reoccupied_before_clearing' },
    { event_id: 'r78', ts_ms: 78_000, type: 'review_needed', incident_id: 'inc', reason: 'reoccupied_before_clearing' },
  ])
  const f = demoFocus(project(timeline, 80_100), 'syn_s8b2', 'hall')

  it('ends the request with a review, hides the notification and never pauses for a claim', () => {
    expect(f.incident?.status).toBe('reoccupied')
    expect(needsCleaning(f.incident)).toBe(false)
    expect(pauseCrossed(79_900, 80_100, f.incident)).toBeNull()
    expect(demoGuide(f, 80_100, null, 'staff-A')).toMatchObject({ step: 'ended', title: 'Guests sat down before the table was cleared' })
  })
})

describe('the illustration follows the staff outcome, the camera data does not change', () => {
  it('clears the dishes from the completion until guests sit down again', () => {
    const at100 = focusAt(100_000, SCRIPT)
    expect(at100.table?.state).toBe('dirty') // raw camera state kept
    expect(staffConfirmed(at100.incident, at100.table)).toBe(true)
    const at119 = focusAt(119_000, SCRIPT)
    expect(at119.table?.state).toBe('clear')
    expect(staffConfirmed(at119.incident, at119.table)).toBe(true)
    const before = focusAt(99_000, SCRIPT)
    expect(staffConfirmed(before.incident, before.table)).toBe(false)
  })

  it('a new visit after the completion is not shown as cleaned (SYNTHETIC)', () => {
    const timeline = lines([
      ...BASE,
      { event_id: 't105', ts_ms: 105_000, type: 'table_state', state: 'occupied', prev_state: 'dirty' },
      { event_id: 't130', ts_ms: 130_000, type: 'table_state', state: 'dirty', prev_state: 'occupied' },
    ])
    const done = [act('acknowledge', 80_000, 1, 'staff-A', SYN), act('staff_completed', 100_000, 2, 'staff-A', SYN)]
    const seated = demoFocus(project(timeline, 110_000, done), 'syn_s8b2', 'hall')
    expect(staffConfirmed(seated.incident, seated.table)).toBe(false)
    const leftAgain = demoFocus(project(timeline, 131_000, done), 'syn_s8b2', 'hall')
    expect(staffConfirmed(leftAgain.incident, leftAgain.table)).toBe(false)
  })
})

describe('one notification per request and session', () => {
  beforeEach(() => resetNotices())

  it('a second raise (polling, remount, reload) changes nothing; a new session raises again', () => {
    const key = noticeKey('rs_one', KEY)
    expect(raiseNotice(key)).toBe(true)
    expect(raiseNotice(key)).toBe(false)
    expect(noticeSnapshot()[key]).toBe('shown')
    closeNotice(key)
    expect(noticeSnapshot()[key]).toBe('closed')
    expect(raiseNotice(key)).toBe(false) // dismissed stays dismissed
    expect(raiseNotice(noticeKey('rs_two', KEY))).toBe(true) // "Run again": a new session
  })
})

describe('demo flow store', () => {
  it('keeps one state outside React and ignores no-op updates', () => {
    resetFlow()
    const before = getFlow()
    setFlow({ phase: 'idle' })
    expect(getFlow()).toBe(before)
    setFlow({ phase: 'starting', error: null })
    expect(getFlow().phase).toBe('starting')
    resetFlow()
  })
})
