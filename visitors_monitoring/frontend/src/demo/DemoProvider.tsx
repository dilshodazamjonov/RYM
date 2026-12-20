/**
 * Stage 8B.2 cleaning demo controller (one per page, above every view).
 *
 * Start: checks the API, creates a fresh shared replay session for demo1 through the real API,
 * remembers where the user was, then switches the app to demo1 / hall at 00:26 and plays at 5x.
 * Nothing is switched or shown as started until the API has stored the session.
 *
 * During the demo it watches forward playback only (a seek never counts): one in-app notification
 * when the request's own cleaning_opened instant is passed, and the two presenter cues (80 s and
 * 100 s) that pause the replay. It never presses a button: claims and completions are the
 * presenter's, and the screen changes only when the API has confirmed them.
 */
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, useSyncExternalStore, type ReactNode } from 'react'
import { ApiError } from '@/data/api/client'
import { sourceLabel } from '@/components/app/scope'
import { catalogEntry } from '@/data/api/catalog'
import { actionErrorMessage, probeStaffSupport, startSession } from '@/data/api/staff'
import { clockLabel, zoneLabel } from '@/domain/format'
import { isEnded, type IncidentView } from '@/domain/projection'
import { setDetailsNote } from '@/state/presentation'
import { useSession } from '@/state/session'
import type { View } from '@/views/routes'
import {
  alertCrossed,
  closeNotice,
  DEMO,
  DEMO_PARAM,
  DEMO_VALUE,
  demoFocus,
  demoGuide,
  demoSessionKey,
  getFlow,
  needsCleaning,
  noticeKey,
  noticeSnapshot,
  pauseAt,
  pauseCrossed,
  raiseNotice,
  readParam,
  RESUME_AFTER_CLAIM_MS,
  setFlow,
  subscribeFlow,
  subscribeNotices,
  writeParams,
  type DemoError,
  type DemoFocus,
  type DemoPhase,
  type Guide,
  type PausePoint,
  type ReturnPoint,
} from './cleaningDemo'

export type { DemoError, DemoPhase }

export interface DemoFigures {
  asOfMs: number
  alertToClaimMs: number | null
  claimToCompletionMs: number | null
  alertToCompletionMs: number | null
}

export type QueueTab = 'active' | 'history'

export interface CleaningDemo {
  /** ?demo=cleaning is set (also for a second browser that joined by link). */
  requested: boolean
  /** Requested and the demo run (demo1 / hall) is on screen. */
  active: boolean
  phase: DemoPhase
  error: DemoError | null
  returnPoint: ReturnPoint | null
  returnLabel: string | null
  sessionId: string | null
  start: () => void
  leave: () => void
  runAgain: () => void
  focus: DemoFocus
  guide: Guide | null
  pausedFor: PausePoint | null
  notice: { visible: boolean; incident: IncidentView | undefined; zone: string | null }
  dismissNotice: () => void
  viewTask: () => void
  /** The queue follows the task (History once it closes) unless the presenter picks a tab. */
  tab: QueueTab
  setTab: (tab: QueueTab) => void
  figures: DemoFigures | null
}

const DemoContext = createContext<CleaningDemo | null>(null)

class SharedOff extends Error {}

function startError(e: unknown): DemoError {
  if (e instanceof SharedOff) {
    return {
      title: 'Shared staff actions are switched off on this API',
      message: 'The demo saves “I’ll take it” and “Mark as cleaned” in a shared session, so it needs them. Nothing is simulated.',
      technical: 'Start the API with DELEVER_VISITORS_ENABLE_STAGE_5B2=true (GET /api/v1/runs/demo1/media answered 404).',
    }
  }
  if (e instanceof ApiError && e.kind === 'network') {
    return { title: 'The API is not reachable', message: 'Check that the API is running, then try again.', technical: e.message }
  }
  if (e instanceof ApiError && e.code === 'run_not_found') {
    return {
      title: 'The hall demo is not loaded in this API',
      message: 'Load the scripted hall run, then try again.',
      technical:
        'Run demo1 (camera hall) was not found. Import Otabek’s sample: python -m delever_visitors.cli.import_table_events ../unoccupied_tables/handoff/sample_table_events.jsonl --run-id demo1 --create-run --camera-config ../unoccupied_tables/configs/sample_camera_hall.json',
    }
  }
  if (e instanceof ApiError) {
    return { title: 'The demo session could not be created', message: actionErrorMessage(e), technical: `HTTP ${e.status ?? '—'}${e.code ? ` · ${e.code}` : ''} · ${e.message}` }
  }
  return { title: 'The demo could not start', message: 'Please try again.', technical: e instanceof Error ? e.message : null }
}

function restorePointer(point: ReturnPoint | null): void {
  if (!point) return
  try {
    if (point.demoSessionPointer) window.localStorage.setItem(demoSessionKey, point.demoSessionPointer)
    else window.localStorage.removeItem(demoSessionKey)
  } catch {
    /* storage unavailable */
  }
}

const label = () => `RYM shift replay ${new Date().toISOString().slice(0, 16)}`

export function DemoProvider({ children, view }: { children: ReactNode; view: View }) {
  const session = useSession()
  const { run, sourceKind, setSourceKind, api, clock, shared, staffMode, projection, selectTable } = session
  const flow = useSyncExternalStore(subscribeFlow, getFlow)
  const { requested, phase, error, returnPoint, expected } = flow
  const busy = useRef(false)

  const active = requested && sourceKind === 'api' && run?.runId === DEMO.runId && run.cameraId === DEMO.cameraId
  const sessionId = staffMode === 'shared' ? shared.sessionId : null
  const focus = useMemo(() => (active ? demoFocus(projection, DEMO.runId, DEMO.cameraId) : { table: undefined, incident: undefined }), [active, projection])
  const incident = focus.incident

  // The latest clock for timers and async steps (updated after each render, never stale).
  const clockRef = useRef(clock)
  useEffect(() => {
    clockRef.current = clock
  })

  // A presenter cue counts only while the replay stands still exactly at it, in this session.
  const stored = flow.pause
  const pausedFor: PausePoint | null =
    active && stored && stored.sessionId === sessionId && !clock.playing && clock.atMs === pauseAt(stored.pausedFor) ? stored.pausedFor : null

  // --- Start, leave, run again ------------------------------------------------------------

  const start = useCallback(() => {
    if (busy.current) return
    busy.current = true
    setFlow({ error: null, phase: 'starting' })
    void (async () => {
      try {
        // A generic 404 means the shared-session routes are off; run_not_found means no demo1.
        if (!(await probeStaffSupport(DEMO.runId))) throw new SharedOff()
        const res = await startSession(DEMO.runId, label())
        const c = clockRef.current
        let pointer: string | null = null
        try {
          pointer = window.localStorage.getItem(demoSessionKey)
        } catch {
          pointer = null
        }
        const point: ReturnPoint = {
          sourceKind,
          runId: api.runId,
          cameraId: run?.cameraId ?? null,
          atMs: c.atMs,
          view,
          speed: c.speed,
          sessionParam: readParam('session'),
          demoSessionPointer: pointer,
        }
        c.pause()
        // The URL first, so the new run picks up the session and the start time.
        writeParams({ [DEMO_PARAM]: DEMO_VALUE, session: res.session.session_id, t: String(DEMO.startMs) })
        c.setSpeed(DEMO.speed)
        if (sourceKind !== 'api') setSourceKind('api')
        api.selectRun(DEMO.runId)
        writeParams({ camera: DEMO.cameraId })
        setFlow({
          requested: true,
          phase: 'switching',
          returnPoint: point,
          pause: null,
          expected: { sessionId: res.session.session_id, seekCount: c.seekCount },
        })
        if (view !== 'staff') window.location.hash = '#/staff'
      } catch (e) {
        setFlow({ error: startError(e), phase: 'idle' })
      } finally {
        busy.current = false
      }
    })()
  }, [api, run, setSourceKind, sourceKind, view])

  const exit = useCallback(
    (navigate: boolean) => {
      const point = getFlow().returnPoint
      setFlow({ requested: false, phase: 'idle', error: null, returnPoint: null, expected: null, pause: null })
      restorePointer(point)
      if (!navigate) {
        writeParams({ [DEMO_PARAM]: null })
        return
      }
      const c = clockRef.current
      c.pause()
      if (point && point.sourceKind !== 'api') {
        // Started from an offline sample (the default page, Stage 8E): back to it and its view.
        writeParams({ [DEMO_PARAM]: null, session: null, run: null, camera: null, t: point.atMs > 0 ? String(point.atMs) : null })
        c.setSpeed(point.speed)
        setSourceKind(point.sourceKind)
        window.location.hash = `#/${point.view}`
      } else if (point && point.runId && point.runId !== DEMO.runId) {
        writeParams({ [DEMO_PARAM]: null, session: point.sessionParam, t: point.atMs > 0 ? String(point.atMs) : null })
        c.setSpeed(point.speed)
        if (point.sourceKind === 'api') {
          api.selectRun(point.runId)
          if (point.cameraId) writeParams({ camera: point.cameraId })
        } else setSourceKind(point.sourceKind)
        window.location.hash = `#/${point.view}`
      } else {
        // Joined by link (no way back recorded): leave the demo and stay on the hall run.
        writeParams({ [DEMO_PARAM]: null })
      }
    },
    [api, setSourceKind],
  )

  const leave = useCallback(() => exit(true), [exit])

  const runAgain = useCallback(() => {
    if (busy.current) return
    busy.current = true
    setFlow({ error: null, phase: 'starting' })
    clockRef.current.pause()
    void (async () => {
      try {
        const res = await startSession(DEMO.runId, label())
        await shared.join(res.session.session_id)
        const c = clockRef.current
        c.setSpeed(DEMO.speed)
        c.seek(DEMO.startMs)
        setFlow({ phase: 'switching', pause: null, expected: { sessionId: res.session.session_id, seekCount: c.seekCount } })
      } catch (e) {
        setFlow({ error: startError(e), phase: 'running' })
      } finally {
        busy.current = false
      }
    })()
  }, [shared])

  // Switching: once the demo run, the new session and 00:26 are all in place, play at 5x.
  useEffect(() => {
    if (phase !== 'switching' || !expected || !run) return
    if (shared.sessionState === 'error' && shared.sessionError) {
      setFlow({ error: { title: 'The demo session could not be joined', message: shared.sessionError, technical: `Session ${expected.sessionId}` }, phase: 'running' })
      return
    }
    if (run.runId !== DEMO.runId || shared.sessionId !== expected.sessionId || shared.sessionState !== 'active') return
    // Wait until the new run's clock exists (its reset counts as a seek) and stands at 00:26.
    if (clock.durationMs !== run.durationMs || clock.seekCount <= expected.seekCount) return
    if (clock.atMs !== DEMO.startMs) {
      clock.seek(DEMO.startMs)
      return
    }
    if (!clock.playing) clock.play()
    setFlow({ phase: 'running', expected: null })
  }, [phase, expected, run, shared.sessionId, shared.sessionState, shared.sessionError, clock])

  // Leaving the demo run by other means (the scenario picker) ends demo mode quietly.
  useEffect(() => {
    if (!requested || phase === 'starting' || phase === 'switching') return
    if (sourceKind !== 'api' || (api.runId !== null && api.runId !== DEMO.runId)) exit(false)
  }, [requested, phase, sourceKind, api.runId, exit])

  // --- Forward playback: one notification, two presenter cues -------------------------------

  // Actions the session already holds for the request after the board's instant. The board is read
  // at the playhead and can lag it, so on a replay of a finished request a cue would fire on stale
  // data, then be dropped with the replay left paused. Such a cue is stale: it never pauses (8E).
  const laterActions = useMemo(
    () => (incident ? (shared.board?.incidents.find((r) => r.incident.incident_id === incident.incidentId)?.hidden_later_actions ?? 0) : 0),
    [incident, shared.board],
  )
  const prev = useRef<{ at: number; seek: number } | null>(null)
  useEffect(() => {
    const p = prev.current
    prev.current = { at: clock.atMs, seek: clock.seekCount }
    if (!active || phase !== 'running' || !p || p.seek !== clock.seekCount || !clock.playing) return
    if (sessionId && incident && alertCrossed(p.at, clock.atMs, incident)) raiseNotice(noticeKey(sessionId, incident.key))
    const cue = laterActions > 0 ? null : pauseCrossed(p.at, clock.atMs, incident)
    if (cue && sessionId) {
      // Pause first, then seek: the cue instant is exact (the claim is stored at 80 000 ms).
      clock.pause()
      clock.seek(pauseAt(cue))
      setFlow({ pause: { sessionId, pausedFor: cue } })
    }
  }, [active, phase, clock, sessionId, incident, laterActions])

  // The claim cue ends when the API has saved a claim: "In progress" shows, then the replay
  // continues to the completion cue. A cue that no longer applies is forgotten.
  const status = incident?.status
  const claimed = incident?.acknowledgedAtMs ?? null
  useEffect(() => {
    if (!active || !stored) return
    if (stored.sessionId !== sessionId) return
    if (clock.playing || clock.atMs !== pauseAt(stored.pausedFor)) {
      // The presenter played or moved away: the cue is over.
      if (clock.playing) setFlow({ pause: null })
      return
    }
    if (stored.pausedFor === 'claim' && status === 'acknowledged' && claimed !== null) {
      const id = window.setTimeout(() => {
        setFlow({ pause: null })
        const c = clockRef.current
        if (!c.playing && c.atMs === DEMO.claimPauseMs) c.play()
      }, RESUME_AFTER_CLAIM_MS)
      return () => window.clearTimeout(id)
    }
    if (status !== undefined && isEnded(status)) setFlow({ pause: null })
  }, [active, stored, sessionId, status, claimed, clock.playing, clock.atMs])

  // Keep the playhead in the URL so a reload (and the join link) resumes at the same instant.
  const lastT = useRef<string | null>(null)
  const second = Math.floor(clock.atMs / 1000)
  useEffect(() => {
    if (!active || phase !== 'running') return
    const pending = readParam('t')
    if (pending !== null && pending !== lastT.current) return // not yet applied by the run
    const value = String(clock.playing ? second * 1000 : clock.atMs)
    if (value === lastT.current) return
    lastT.current = value
    writeParams({ t: value })
  }, [active, phase, second, clock.playing, clock.atMs])

  // --- Task queue tab ---------------------------------------------------------------------------

  const closed = status !== undefined && isEnded(status)
  const [picked, setPicked] = useState<{ tab: QueueTab; closed: boolean } | null>(null)
  const followTab: QueueTab = closed ? 'history' : 'active'
  const tab: QueueTab = picked && picked.closed === closed ? picked.tab : followTab
  const setTab = useCallback((next: QueueTab) => setPicked({ tab: next, closed }), [closed])

  // --- Notification ---------------------------------------------------------------------------

  const notices = useSyncExternalStore(subscribeNotices, noticeSnapshot)
  const key = active && sessionId && incident ? noticeKey(sessionId, incident.key) : null
  const visible = key !== null && notices[key] === 'shown' && needsCleaning(incident) && clock.atMs >= (incident?.openedAtMs ?? Infinity)
  // Gone once taken: a request that no longer needs cleaning closes its notification for this
  // session, so rewinding across the alert never shows it again (Stage 8E).
  const handled = key !== null && incident !== undefined && clock.atMs >= incident.openedAtMs && !needsCleaning(incident)
  useEffect(() => {
    if (handled && key && notices[key] === 'shown') closeNotice(key)
  }, [handled, key, notices])
  const zone = zoneLabel(run?.tables.find((t) => t.tableId === DEMO.tableId)?.zone ?? null)

  const dismissNotice = useCallback(() => {
    if (key) closeNotice(key)
  }, [key])

  const focusAttempt = useRef(0)
  const viewTask = useCallback(() => {
    if (key) closeNotice(key)
    setPicked({ tab: 'active', closed })
    selectTable(DEMO.tableId)
    if (window.location.hash !== '#/staff') window.location.hash = '#/staff'
    // Focus the task's first action once its card is on screen (it may need a view switch).
    const attempt = ++focusAttempt.current
    let tries = 0
    const tick = () => {
      if (attempt !== focusAttempt.current) return
      const card = document.querySelector<HTMLElement>(`[data-testid="task-${DEMO.tableId}"]`)
      const target = card?.querySelector<HTMLElement>('[data-task-action]') ?? card?.querySelector<HTMLElement>('button')
      if (target) {
        target.scrollIntoView({ block: 'nearest' })
        target.focus()
        return
      }
      if (++tries < 60) window.requestAnimationFrame(tick)
    }
    window.requestAnimationFrame(tick)
  }, [key, closed, selectTable])

  // --- Figures from the shared session (never recomputed here) -----------------------------

  const w = active ? shared.board?.workflow : undefined
  const figures: DemoFigures | null = w
    ? {
        asOfMs: w.as_of_ms,
        alertToClaimMs: w.alert_to_claim.mean_ms,
        claimToCompletionMs: w.assignment_to_completion.mean_ms,
        alertToCompletionMs: w.alert_to_completion?.mean_ms ?? null,
      }
    : null

  const guide = active ? demoGuide(focus, clock.atMs, pausedFor, staffMode === 'shared' ? shared.actorId : null) : null

  // Technical strings stay in Details.
  useEffect(() => {
    setDetailsNote(
      'cleaning-demo',
      active
        ? {
            title: 'Cleaning demo',
            rows: [
              ['Run', `${DEMO.runId} / ${DEMO.cameraId} (scripted sample events, not camera inference)`],
              ['Shared session', sessionId ?? 'connecting…'],
              ['Presenter cues', `${clockLabel(DEMO.claimPauseMs)} “I’ll take it” · ${clockLabel(DEMO.completionPauseMs)} “Mark as cleaned” (pauses only; nothing is pressed for you)`],
              ['Started at', `${clockLabel(DEMO.startMs)}, ${DEMO.speed}× speed`],
              ['Way back', returnPoint ? `${returnPoint.runId ?? returnPoint.sourceKind} · ${clockLabel(returnPoint.atMs)} · ${returnPoint.view}` : 'joined by link (none recorded)'],
            ],
          }
        : null,
    )
  }, [active, sessionId, returnPoint])

  // A start or join failure: the technical text is also kept in Details.
  useEffect(() => {
    setDetailsNote(
      'cleaning-demo-error',
      error ? { title: 'Cleaning demo · last problem', rows: [['Problem', error.title], ['Technical', error.technical ?? '—']] } : null,
    )
  }, [error])

  const returnLabel = returnPoint
    ? returnPoint.sourceKind !== 'api'
      ? sourceLabel(returnPoint.sourceKind, null)
      : (catalogEntry(returnPoint.runId)?.label ?? returnPoint.runId ?? 'previous view')
    : null

  const value: CleaningDemo = {
    requested,
    active,
    phase,
    error,
    returnPoint,
    returnLabel,
    sessionId,
    start,
    leave,
    runAgain,
    focus,
    guide,
    pausedFor,
    notice: { visible, incident, zone },
    dismissNotice,
    viewTask,
    tab,
    setTab,
    figures,
  }
  return <DemoContext.Provider value={value}>{children}</DemoContext.Provider>
}

// eslint-disable-next-line react-refresh/only-export-components
export function useCleaningDemo(): CleaningDemo {
  const demo = useContext(DemoContext)
  if (!demo) throw new Error('useCleaningDemo must be used inside DemoProvider')
  return demo
}
