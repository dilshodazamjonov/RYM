import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { incidentKey } from '@/domain/events'
import type { StaffAction } from '@/domain/projection'
import { ApiError } from './client'
import {
  actionErrorMessage,
  fetchBoard,
  fetchCameraVerification,
  joinSession,
  postAction,
  probeStaffSupport,
  SESSION_ID_PATTERN,
  startSession,
  supportsCompletion,
  type StaffActionType,
  type StaffBoard,
} from './staff'

export type Support = 'off' | 'checking' | 'supported' | 'unsupported' | 'error'

export interface PendingAction {
  actionType: StaffActionType
  recordingTsMs: number
  idempotencyKey: string
  state: 'sending' | 'uncertain' | 'refused'
  message: string | null
}

export interface SharedStaff {
  support: Support
  supportError: string | null
  sessionId: string | null
  sessionState: 'none' | 'joining' | 'active' | 'error'
  sessionError: string | null
  actorId: string
  setActorId: (id: string) => void
  startClean: () => Promise<void>
  join: (id: string) => Promise<void>
  /** Latest board at or before the playhead, for this run, camera and session. */
  board: StaffBoard | null
  boardError: string | null
  /** Server-confirmed actions as projection inputs (never local guesses). */
  actions: StaffAction[]
  pending: Record<string, PendingAction>
  notice: Record<string, string>
  /**
   * Stage 7: does this API store "Mark as cleaned"? null until a board has been read; false
   * on an older API (the button is then shown as unavailable, never as a local fake).
   */
  completionSupported: boolean | null
  /** Stage 8B.1: the API's camera-verification setting (null: unknown, keep the browser default). */
  apiCameraVerification: boolean | null
  submit: (incidentId: string, actionType: StaffActionType, recordingTsMs: number) => Promise<void>
  retry: (incidentId: string) => Promise<void>
  refresh: () => void
}

/** Board cadence: never per frame (contract: seek/pause and ~1–2 s). */
const PLAYING_MS = 1500
const PAUSED_MS = 2000
const SEEK_DEBOUNCE_MS = 120

const ACTOR_KEY = 'rym.actor'
const sessionStorageKey = (runId: string) => `rym.session.${runId}`

function randomActor(): string {
  const names = ['aziz', 'malika', 'jasur', 'nilufar', 'timur', 'dilnoza', 'sardor', 'zarina']
  return `staff-${names[Math.floor(Math.random() * names.length)]}-${Math.floor(Math.random() * 90 + 10)}`
}

function readUrlSession(): string | null {
  return new URLSearchParams(window.location.search).get('session')
}

function writeUrlSession(id: string | null): void {
  const url = new URL(window.location.href)
  if (id) url.searchParams.set('session', id)
  else url.searchParams.delete('session')
  window.history.replaceState(null, '', url)
}

interface Args {
  enabled: boolean
  runId: string | null
  cameraId: string | null
  atMs: number
  playing: boolean
  viewKey: string
}

export function useSharedStaff({ enabled, runId, cameraId, atMs, playing, viewKey }: Args): SharedStaff {
  const [support, setSupport] = useState<Support>('off')
  const [supportError, setSupportError] = useState<string | null>(null)
  const [sessionId, setSessionId] = useState<string | null>(null)
  const [sessionState, setSessionState] = useState<SharedStaff['sessionState']>('none')
  const [sessionError, setSessionError] = useState<string | null>(null)
  const [actorId, setActorIdState] = useState<string>(() => {
    const saved = window.localStorage.getItem(ACTOR_KEY)
    if (saved) return saved
    const fresh = randomActor()
    window.localStorage.setItem(ACTOR_KEY, fresh)
    return fresh
  })
  const [board, setBoard] = useState<StaffBoard | null>(null)
  const [apiVerification, setApiVerification] = useState<{ runId: string; value: boolean | null } | null>(null)
  const [boardError, setBoardError] = useState<string | null>(null)
  const [pending, setPending] = useState<Record<string, PendingAction>>({})
  const [notice, setNotice] = useState<Record<string, string>>({})
  const atRef = useRef(atMs)
  atRef.current = atMs
  const seq = useRef(0)
  const inflight = useRef<AbortController | null>(null)
  const inflightWrites = useRef(new Set<string>())

  const setActorId = useCallback((id: string) => {
    const clean = id.trim().slice(0, 64)
    if (!clean) return
    window.localStorage.setItem(ACTOR_KEY, clean)
    setActorIdState(clean)
  }, [])

  // Capability: does this API serve the 5B.2 staff routes?
  useEffect(() => {
    if (!enabled || !runId) {
      setSupport('off')
      return
    }
    const controller = new AbortController()
    setSupport('checking')
    probeStaffSupport(runId, { signal: controller.signal })
      .then((ok) => {
        if (!controller.signal.aborted) setSupport(ok ? 'supported' : 'unsupported')
      })
      .catch((e: unknown) => {
        if (controller.signal.aborted) return
        setSupport('error')
        setSupportError(e instanceof Error ? e.message : 'Capability check failed.')
      })
    return () => controller.abort()
  }, [enabled, runId])

  // Stage 8B.1: follow the API's camera-verification setting even before a session exists.
  useEffect(() => {
    if (support !== 'supported' || !runId) return
    const controller = new AbortController()
    fetchCameraVerification(runId, { signal: controller.signal })
      .then((value) => {
        if (!controller.signal.aborted) setApiVerification({ runId, value })
      })
      .catch(() => {
        if (!controller.signal.aborted) setApiVerification({ runId, value: null })
      })
    return () => controller.abort()
  }, [support, runId])

  // Restore the session for this run: URL first, then this browser's last session.
  useEffect(() => {
    setBoard(null)
    setPending({})
    setNotice({})
    if (support !== 'supported' || !runId) {
      setSessionId(null)
      setSessionState('none')
      return
    }
    const wanted = readUrlSession() ?? window.localStorage.getItem(sessionStorageKey(runId))
    if (!wanted || !SESSION_ID_PATTERN.test(wanted)) {
      setSessionId(null)
      setSessionState('none')
      return
    }
    let cancelled = false
    setSessionState('joining')
    joinSession(runId, wanted)
      .then((res) => {
        if (cancelled) return
        setSessionId(res.session.session_id)
        setSessionState('active')
        setSessionError(null)
        window.localStorage.setItem(sessionStorageKey(runId), res.session.session_id)
        writeUrlSession(res.session.session_id)
      })
      .catch((e: unknown) => {
        if (cancelled) return
        setSessionId(null)
        setSessionState('error')
        setSessionError(e instanceof ApiError && e.code === 'replay_session_conflict' ? 'That session belongs to another run.' : actionErrorMessage(e))
        writeUrlSession(null)
      })
    return () => {
      cancelled = true
    }
  }, [support, runId])

  const startClean = useCallback(async () => {
    if (!runId) return
    setSessionState('joining')
    try {
      const res = await startSession(runId, `RYM session ${new Date().toISOString().slice(0, 16)}`)
      setBoard(null)
      setPending({})
      setNotice({})
      setSessionId(res.session.session_id)
      setSessionState('active')
      setSessionError(null)
      window.localStorage.setItem(sessionStorageKey(runId), res.session.session_id)
      writeUrlSession(res.session.session_id)
    } catch (e) {
      setSessionState('error')
      setSessionError(actionErrorMessage(e))
    }
  }, [runId])

  const join = useCallback(
    async (id: string) => {
      if (!runId) return
      const clean = id.trim()
      if (!SESSION_ID_PATTERN.test(clean)) {
        setSessionError('Session ids use letters, digits and . _ : - (up to 64).')
        return
      }
      setSessionState('joining')
      try {
        const res = await joinSession(runId, clean)
        setBoard(null)
        setPending({})
        setNotice({})
        setSessionId(res.session.session_id)
        setSessionState('active')
        setSessionError(null)
        window.localStorage.setItem(sessionStorageKey(runId), res.session.session_id)
        writeUrlSession(res.session.session_id)
      } catch (e) {
        setSessionState('error')
        setSessionError(actionErrorMessage(e))
      }
    },
    [runId],
  )

  const key = support === 'supported' && sessionState === 'active' && runId && cameraId && sessionId ? `${runId}|${cameraId}|${sessionId}` : null

  // Board reads: abort the previous read, ignore anything but the latest.
  const read = useCallback(() => {
    if (!key || !runId || !cameraId || !sessionId) return
    inflight.current?.abort()
    const controller = new AbortController()
    inflight.current = controller
    const mySeq = ++seq.current
    const asOf = atRef.current
    fetchBoard(runId, sessionId, asOf, cameraId, { signal: controller.signal })
      .then((b) => {
        if (mySeq !== seq.current || controller.signal.aborted) return
        if (b.timeline.as_of_ms > atRef.current) return // a late read after a rewind
        setBoard(b)
        setBoardError(null)
      })
      .catch((e: unknown) => {
        if (mySeq !== seq.current || controller.signal.aborted || (e instanceof ApiError && e.kind === 'aborted')) return
        setBoardError(actionErrorMessage(e))
      })
  }, [key, runId, cameraId, sessionId])

  useEffect(() => {
    inflight.current?.abort()
    seq.current += 1
    setBoard(null)
    if (key) read()
    return () => inflight.current?.abort()
  }, [key, read])

  useEffect(() => {
    if (playing || !key) return
    const id = window.setTimeout(read, SEEK_DEBOUNCE_MS)
    return () => window.clearTimeout(id)
  }, [atMs, playing, key, read, viewKey])

  // Keep both clients in step while playing AND while paused (reads only).
  useEffect(() => {
    if (!key) return
    const id = window.setInterval(read, playing ? PLAYING_MS : PAUSED_MS)
    return () => window.clearInterval(id)
  }, [playing, key, read])

  // When a newer board confirms an uncertain write, clear it.
  useEffect(() => {
    if (!board) return
    setPending((p) => {
      let changed = false
      const next = { ...p }
      for (const [incidentId, pa] of Object.entries(p)) {
        if (pa.state !== 'uncertain') continue
        const item = board.incidents.find((i) => i.incident.incident_id === incidentId)
        const stored =
          pa.actionType === 'acknowledge'
            ? item?.assignment?.actor_id === actorId && item.assignment.acknowledged_at_ms === pa.recordingTsMs
            : pa.actionType === 'staff_completed'
              ? item?.completion?.actor_id === actorId && item.completion.completed_at_ms === pa.recordingTsMs
              : item?.staff_review?.actor_id === actorId && item.staff_review.requested_at_ms === pa.recordingTsMs
        if (stored) {
          delete next[incidentId]
          changed = true
        }
      }
      return changed ? next : p
    })
  }, [board, actorId])

  const send = useCallback(
    async (incidentId: string, actionType: StaffActionType, recordingTsMs: number, idempotencyKey: string) => {
      if (!runId || !cameraId || !sessionId) return
      if (inflightWrites.current.has(incidentId)) return // no double submission
      inflightWrites.current.add(incidentId)
      setPending((p) => ({ ...p, [incidentId]: { actionType, recordingTsMs, idempotencyKey, state: 'sending', message: null } }))
      try {
        const res = await postAction({ runId, incidentId, sessionId, cameraId, actionType, actorId, recordingTsMs, idempotencyKey })
        setPending((p) => {
          const next = { ...p }
          delete next[incidentId]
          return next
        })
        setNotice((n) => ({
          ...n,
          [incidentId]: res.replayed
            ? 'Already stored earlier; nothing new was recorded.'
            : actionType === 'acknowledge'
              ? `Stored: taken by ${res.action.actor_id}.`
              : actionType === 'staff_completed'
                ? res.state.staff_status === 'staff_completed' || res.state.staff_status === 'verification_review'
                  ? `Stored: marked cleaned by ${res.action.actor_id}. Your assignment is closed; the camera check continues.`
                  : `Stored: marked cleaned by ${res.action.actor_id}. The task is completed.`
                : `Stored: review requested by ${res.action.actor_id}.`,
        }))
      } catch (e) {
        const uncertain = e instanceof ApiError && (e.kind === 'network' || (e.status !== null && e.status >= 500))
        setPending((p) => ({
          ...p,
          [incidentId]: { actionType, recordingTsMs, idempotencyKey, state: uncertain ? 'uncertain' : 'refused', message: actionErrorMessage(e) },
        }))
      } finally {
        inflightWrites.current.delete(incidentId)
        read() // reconcile with the server either way
      }
    },
    [runId, cameraId, sessionId, actorId, read],
  )

  const submit = useCallback(
    async (incidentId: string, actionType: StaffActionType, recordingTsMs: number) => {
      // A new press gets a new key; a retry of the same uncertain press reuses its key.
      const existing = pending[incidentId]
      const sameAction = existing && existing.actionType === actionType && existing.recordingTsMs === Math.round(recordingTsMs)
      const idempotencyKey = sameAction && existing.state === 'uncertain' ? existing.idempotencyKey : crypto.randomUUID()
      await send(incidentId, actionType, Math.round(recordingTsMs), idempotencyKey)
    },
    [pending, send],
  )

  const retry = useCallback(
    async (incidentId: string) => {
      const pa = pending[incidentId]
      if (pa) await send(incidentId, pa.actionType, pa.recordingTsMs, pa.idempotencyKey)
    },
    [pending, send],
  )

  // Server-confirmed actions -> projection inputs (only those at or before the board instant).
  const visibleBoard = board && key && `${board.run_id}|${cameraId}|${board.session_id}` === key && board.timeline.as_of_ms <= atMs ? board : null
  const actions = useMemo<StaffAction[]>(() => {
    if (!visibleBoard || !runId) return []
    const out: StaffAction[] = []
    let seqNo = 0
    for (const item of visibleBoard.incidents) {
      const k = incidentKey(runId, item.incident.camera_id, item.incident.incident_id)
      if (item.assignment) {
        out.push({ incidentKey: k, kind: 'acknowledge', atMs: item.assignment.acknowledged_at_ms, seq: ++seqNo, actor: item.assignment.actor_id, shared: true })
      }
      const review = item.staff_review
      if (review && typeof review.requested_at_ms === 'number' && typeof review.actor_id === 'string') {
        out.push({ incidentKey: k, kind: 'still_in_use', atMs: review.requested_at_ms, seq: ++seqNo, actor: review.actor_id, shared: true })
      }
      const done = item.completion
      if (done) {
        out.push({
          incidentKey: k,
          kind: 'staff_completed',
          atMs: done.completed_at_ms,
          seq: ++seqNo,
          actor: done.actor_id,
          shared: true,
          graceMs: done.verification_grace_ms,
        })
      }
    }
    return out
  }, [visibleBoard, runId])

  return {
    support,
    supportError,
    sessionId,
    sessionState,
    sessionError,
    actorId,
    setActorId,
    startClean,
    join,
    board: visibleBoard,
    boardError,
    completionSupported: board ? supportsCompletion(board) : null,
    apiCameraVerification: support === 'supported' && apiVerification?.runId === runId ? apiVerification.value : null,
    actions,
    pending,
    notice,
    submit,
    retry,
    refresh: read,
  }
}
