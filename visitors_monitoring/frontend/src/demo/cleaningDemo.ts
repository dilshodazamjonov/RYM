/**
 * Stage 8B.2: the interactive cleaning demonstration in Staff (pure rules and small stores).
 *
 * The demo always runs on the existing scripted hall run (demo1 / hall, Otabek's sample) through
 * the real API, in a fresh shared replay session. Everything the viewer sees is derived from the
 * run's own events (guests leave at 31 s, the cleaning_opened event at 76 s, the camera's clear at
 * 119 s) and from the session's server-confirmed staff actions. The two guided pauses (80 s and
 * 100 s) are presenter cues from the 8B.2 brief: they pause the replay and never press a button.
 */
import { tableKey } from '@/domain/events'
import { clockLabel, durationLabel } from '@/domain/format'
import { isEnded, type IncidentView, type Projection, type TableView } from '@/domain/projection'
import type { Speed } from '@/replay/clock'

export const DEMO = {
  runId: 'demo1',
  cameraId: 'hall',
  tableId: 'T04',
  /** Start a few seconds before the guests leave (31 s in demo1). */
  startMs: 26_000,
  speed: 5 as Speed,
  /** Presenter cue: pause for "I'll take it". */
  claimPauseMs: 80_000,
  /** Presenter cue: pause for "Mark as cleaned". */
  completionPauseMs: 100_000,
} as const

/** URL marker of demo mode (?demo=cleaning): survives reload and travels with the join link. */
export const DEMO_PARAM = 'demo'
export const DEMO_VALUE = 'cleaning'
/** How long "In progress" stays on screen before the replay continues to the next cue. */
export const RESUME_AFTER_CLAIM_MS = 1200

export type PausePoint = 'claim' | 'completion'

export interface DemoFocus {
  table: TableView | undefined
  incident: IncidentView | undefined
}

/** Table 04 and its latest request (an open one first) at the projection's instant. */
export function demoFocus(projection: Projection | null, runId: string, cameraId: string, tableId: string = DEMO.tableId): DemoFocus {
  if (!projection) return { table: undefined, incident: undefined }
  const table = projection.tables.get(tableKey(runId, cameraId, tableId))
  const forTable = projection.incidents.filter((i) => i.tableId === tableId && i.cameraId === cameraId)
  const incident = forTable.find((i) => !isEnded(i.status)) ?? forTable.at(-1)
  return { table, incident }
}

/** Open and nobody has taken it ("Still in use" keeps it open and unclaimed). */
export function needsCleaning(incident: IncidentView | undefined): boolean {
  return incident !== undefined && (incident.status === 'open' || incident.status === 'review') && incident.acknowledgedAtMs === null
}

/** True when forward playback from prevMs to atMs passed the request's own cleaning_opened instant. */
export function alertCrossed(prevMs: number, atMs: number, incident: IncidentView | undefined): boolean {
  return incident !== undefined && atMs > prevMs && prevMs < incident.openedAtMs && incident.openedAtMs <= atMs
}

/**
 * The presenter cue reached by forward playback, if it applies: the claim cue only while the task
 * still needs cleaning, the completion cue only while it is in progress. Never on a seek.
 */
export function pauseCrossed(prevMs: number, atMs: number, incident: IncidentView | undefined): PausePoint | null {
  if (atMs <= prevMs || incident === undefined) return null
  if (prevMs < DEMO.claimPauseMs && atMs >= DEMO.claimPauseMs && needsCleaning(incident)) return 'claim'
  if (prevMs < DEMO.completionPauseMs && atMs >= DEMO.completionPauseMs && incident.status === 'acknowledged') return 'completion'
  return null
}

export const pauseAt = (p: PausePoint): number => (p === 'claim' ? DEMO.claimPauseMs : DEMO.completionPauseMs)

export type GuideStep =
  | 'waiting'
  | 'seated'
  | 'left'
  | 'alert'
  | 'review'
  | 'in_progress'
  | 'completed'
  | 'awaiting'
  | 'ended'

export interface Guide {
  step: GuideStep
  title: string
  detail: string
  tone: 'check' | 'progress' | 'good' | 'unknown' | 'free'
  /** The presenter cue the replay is paused at, if any. */
  paused: PausePoint | null
}

const you = (who: string | null, me: string | null) => (who ? `${who}${me && who === me ? ' (you)' : ''}` : 'staff')

/**
 * What the presenter sees next to the task queue, from events and saved actions only. The interval
 * between the guests leaving and the alert is read from the events (45 s in demo1), never assumed.
 */
export function demoGuide(focus: DemoFocus, atMs: number, pausedFor: PausePoint | null, me: string | null): Guide {
  const { table, incident } = focus
  const left = incident?.dirtySinceMs ?? table?.dirtySinceMs ?? null
  if (incident) {
    switch (incident.status) {
      case 'open': {
        const after = left !== null ? `Raised ${durationLabel(incident.openedAtMs - left)} after the guests left (camera events at ${clockLabel(left)} and ${clockLabel(incident.openedAtMs)}).` : `Raised at ${clockLabel(incident.openedAtMs)}.`
        return {
          step: 'alert',
          title: 'Table 04 needs cleaning',
          detail: pausedFor === 'claim' ? `Paused: press “I’ll take it” on the task. ${after}` : after,
          tone: 'check',
          paused: pausedFor === 'claim' ? 'claim' : null,
        }
      }
      case 'review':
        return {
          step: 'review',
          title: 'Marked “Still in use”',
          detail: 'The request stays open. Press “I’ll take it” when the table is free.',
          tone: 'unknown',
          paused: pausedFor === 'claim' ? 'claim' : null,
        }
      case 'acknowledged': {
        const mine = me !== null && incident.acknowledgedBy === me
        const detail =
          pausedFor === 'completion'
            ? mine
              ? 'Paused: press “Mark as cleaned” when the table is clean.'
              : `Paused: waiting for ${you(incident.acknowledgedBy, me)} to press “Mark as cleaned”.`
            : `Taken at ${clockLabel(incident.acknowledgedAtMs ?? atMs)}. Waiting for “Mark as cleaned”.`
        return { step: 'in_progress', title: `In progress · ${you(incident.acknowledgedBy, me)}`, detail, tone: 'progress', paused: pausedFor === 'completion' ? 'completion' : null }
      }
      case 'completed':
        return {
          step: 'completed',
          title: 'Completed · Staff confirmed',
          detail: `Marked cleaned by ${you(incident.completedBy, me)} at ${clockLabel(incident.completedAtMs ?? atMs)}.`,
          tone: 'good',
          paused: null,
        }
      case 'repeat':
        return { step: 'completed', title: 'Completed · Staff confirmed', detail: 'This alert repeats a visit that was already marked cleaned.', tone: 'good', paused: null }
      case 'awaiting_verification':
        return { step: 'awaiting', title: 'Marked cleaned · waiting for the camera', detail: 'Camera verification is switched on for this API.', tone: 'good', paused: null }
      case 'verify_review':
        return { step: 'awaiting', title: 'Needs review · the camera still sees it uncleared', detail: 'Camera verification is switched on for this API.', tone: 'check', paused: null }
      case 'reoccupied':
        return {
          step: 'ended',
          title: 'Guests sat down before the table was cleared',
          detail: 'The request ended and needs a manager’s review. Nothing was marked cleaned.',
          tone: 'unknown',
          paused: null,
        }
      case 'dismissed':
        return { step: 'ended', title: 'Monitoring disabled', detail: 'The request closed without cleaning. It is not counted as a cleaning.', tone: 'unknown', paused: null }
      case 'unconfirmed':
        return { step: 'ended', title: 'Needs review', detail: 'The request closed without a confirmed clear table.', tone: 'unknown', paused: null }
      case 'resolved':
        return {
          step: 'ended',
          title: incident.completedAtMs !== null ? 'Cleared · camera verified' : 'The camera saw the table clear first',
          detail: incident.completedAtMs !== null ? 'Camera verification is switched on for this API.' : 'Closed before anyone took it; not a staff completion.',
          tone: 'good',
          paused: null,
        }
    }
  }
  if (!table || table.sinceMs === null) return { step: 'waiting', title: 'Waiting for the camera’s first view', detail: 'Table 04 by the window.', tone: 'unknown', paused: null }
  if (table.state === 'occupied') return { step: 'seated', title: 'Guests are seated at Table 04', detail: 'The camera sees the table occupied.', tone: 'good', paused: null }
  if (table.state === 'dirty' && left !== null) {
    return {
      step: 'left',
      title: 'The guests left · dishes remain',
      detail: `Vacant for ${clockLabel(Math.max(0, atMs - left))}. The camera waits before it raises a cleaning request.`,
      tone: 'check',
      paused: null,
    }
  }
  return { step: 'waiting', title: 'Table 04 by the window', detail: 'Nothing to do yet.', tone: 'free', paused: null }
}

// --- URL and per-tab storage ---------------------------------------------------------------

export function readParam(name: string): string | null {
  return new URLSearchParams(window.location.search).get(name)
}

export function writeParams(values: Record<string, string | null>): void {
  const url = new URL(window.location.href)
  for (const [k, v] of Object.entries(values)) {
    if (v === null) url.searchParams.delete(k)
    else url.searchParams.set(k, v)
  }
  window.history.replaceState(null, '', url)
}

export const demoRequested = (): boolean => readParam(DEMO_PARAM) === DEMO_VALUE

/** Where "Back" returns to: the run, time and view the demo was started from (this tab only). */
export interface ReturnPoint {
  sourceKind: 'sample' | 'contract' | 'api'
  runId: string | null
  cameraId: string | null
  atMs: number
  view: 'staff' | 'manager' | 'floor' | 'replay'
  speed: Speed
  /** ?session= of the original run, restored on the way back. */
  sessionParam: string | null
  /** This browser's remembered demo1 session before the demo (restored, so the demo stays private). */
  demoSessionPointer: string | null
}

const RETURN_KEY = 'rym.demo.return'
const PAUSE_KEY = 'rym.demo.pause'
const NOTICE_KEY = 'rym.demo.notices'
export const demoSessionKey = `rym.session.${DEMO.runId}`

function readJson<T>(key: string): T | null {
  try {
    const raw = window.sessionStorage.getItem(key)
    return raw ? (JSON.parse(raw) as T) : null
  } catch {
    return null
  }
}

function writeJson(key: string, value: unknown): void {
  try {
    if (value === null) window.sessionStorage.removeItem(key)
    else window.sessionStorage.setItem(key, JSON.stringify(value))
  } catch {
    /* storage may be unavailable (private mode); the demo still works without it */
  }
}


/** A presenter cue the replay is paused at; it survives a reload (same session, same instant). */
export interface StoredPause {
  sessionId: string
  pausedFor: PausePoint
}

export interface DemoError {
  title: string
  message: string
  /** Shown only inside a "Technical details" disclosure. */
  technical: string | null
}

export type DemoPhase = 'idle' | 'starting' | 'switching' | 'running'

/**
 * The demo's flow, kept outside React so effects can advance it without re-render loops and so
 * it survives remounts. The cue and the way back are also kept per tab for a reload.
 */
export interface DemoFlow {
  requested: boolean
  phase: DemoPhase
  error: DemoError | null
  returnPoint: ReturnPoint | null
  /** The session being switched to and the clock's seek count when the switch began. */
  expected: { sessionId: string; seekCount: number } | null
  pause: StoredPause | null
}

let flow: DemoFlow | null = null
const flowListeners = new Set<() => void>()

function initialFlow(): DemoFlow {
  const requested = typeof window !== 'undefined' && demoRequested()
  return {
    requested,
    phase: requested ? 'running' : 'idle',
    error: null,
    returnPoint: readJson<ReturnPoint>(RETURN_KEY),
    expected: null,
    pause: readJson<StoredPause>(PAUSE_KEY),
  }
}

export function getFlow(): DemoFlow {
  if (flow === null) flow = initialFlow()
  return flow
}

export function setFlow(patch: Partial<DemoFlow>): void {
  const current = getFlow()
  const next = { ...current, ...patch }
  if ((Object.keys(patch) as (keyof DemoFlow)[]).every((k) => current[k] === next[k])) return
  flow = next
  if ('returnPoint' in patch) writeJson(RETURN_KEY, next.returnPoint)
  if ('pause' in patch) writeJson(PAUSE_KEY, next.pause)
  flowListeners.forEach((l) => l())
}

export function subscribeFlow(listener: () => void): () => void {
  flowListeners.add(listener)
  return () => flowListeners.delete(listener)
}

/** Test helper: start from a clean flow. */
export function resetFlow(next: Partial<DemoFlow> = {}): void {
  flow = { requested: false, phase: 'idle', error: null, returnPoint: null, expected: null, pause: null, ...next }
  flowListeners.forEach((l) => l())
}

// --- In-app notification store (outside React: no duplicates from remounts or polling) -----

export type NoticeState = 'shown' | 'closed'
let notices: Record<string, NoticeState> | null = null
const noticeListeners = new Set<() => void>()

function loadNotices(): Record<string, NoticeState> {
  if (notices === null) notices = readJson<Record<string, NoticeState>>(NOTICE_KEY) ?? {}
  return notices
}

/** One notification per shared session and request. */
export const noticeKey = (sessionId: string, incidentKey: string): string => `${sessionId}|${incidentKey}`

export function noticeState(key: string): NoticeState | undefined {
  return loadNotices()[key]
}

function setNotice(key: string, state: NoticeState): void {
  const current = loadNotices()
  if (current[key] === state) return
  notices = { ...current, [key]: state }
  writeJson(NOTICE_KEY, notices)
  noticeListeners.forEach((l) => l())
}

/** Show the notification once: a second call (polling, remount, reload) changes nothing. */
export function raiseNotice(key: string): boolean {
  if (loadNotices()[key] !== undefined) return false
  setNotice(key, 'shown')
  return true
}

export const closeNotice = (key: string): void => setNotice(key, 'closed')

export function subscribeNotices(listener: () => void): () => void {
  noticeListeners.add(listener)
  return () => noticeListeners.delete(listener)
}

export function noticeSnapshot(): Record<string, NoticeState> {
  return loadNotices()
}

/** Test helper: forget every notification of this tab. */
export function resetNotices(): void {
  notices = {}
  writeJson(NOTICE_KEY, null)
  noticeListeners.forEach((l) => l())
}
