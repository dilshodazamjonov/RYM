import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { loadApiRun } from '@/data/api/apiRun'
import { useApiData, type ApiData } from '@/data/api/useApiData'
import { loadContractRun } from '@/data/contract/contractSample'
import { loadSampleRun } from '@/data/sample/sampleShift'
import type { LoadedRun, SourceKind } from '@/data/types'
import { computeManagerMetrics, type ManagerMetrics } from '@/domain/metrics'
import { managerMetricsFromSnapshot } from '@/data/api/snapshotMetrics'
import { LOCAL_CAMERA_VERIFICATION, project, type Projection, type StaffAction, type StaffActionKind } from '@/domain/projection'
import { useRunClock, type RunClock } from '@/replay/useRunClock'
import { SPEEDS, type Speed } from '@/replay/clock'
import { useAnalyticsSync, type AnalyticsSync } from '@/data/api/useAnalyticsSync'
import { useSharedStaff, type SharedStaff } from '@/data/api/useSharedStaff'
import { isManagerView, type View } from '@/views/routes'

export interface Session {
  sourceKind: SourceKind
  setSourceKind: (kind: SourceKind) => void
  api: ApiData
  /** The selected run, or null while API data is loading or unavailable. */
  run: LoadedRun | null
  loadError: string | null
  clock: RunClock
  projection: Projection | null
  metrics: ManagerMetrics | null
  actions: readonly StaffAction[]
  act: (incidentKey: string, kind: StaffActionKind) => void
  /**
   * How staff buttons behave: 'local' (this browser only), 'shared' (stored in an API
   * replay session), 'needs-session' (API supports sharing; join or start a session first)
   * or 'checking'.
   */
  staffMode: 'local' | 'shared' | 'needs-session' | 'checking'
  shared: SharedStaff
  /**
   * Stage 8B.1: camera verification after "Mark as cleaned". False (MVP default): the
   * employee's completion closes the task. Shared sessions follow the API's setting.
   */
  cameraVerification: boolean
  selectedTableId: string | null
  selectTable: (tableId: string | null) => void
  /** Backend analytics snapshots (API source only), synced to the run clock. */
  analytics: AnalyticsSync
  /**
   * Full-recording summary: a direct Manager visit with no time and no replay activity
   * shows the whole recording. Any play, seek or restart switches to following the replay.
   */
  summary: boolean
  setSummary: (on: boolean) => void
  /** The instant Manager figures describe: the run end in summary mode, else the playhead. */
  managerAtMs: number
}

const SessionContext = createContext<Session | null>(null)
const NO_ACTIONS: StaffAction[] = []

/** ?speed=1|2|5|10 sets the initial playback speed (default 5x). */
function initialSpeed(): Speed {
  const v = Number(new URLSearchParams(window.location.search).get('speed'))
  return (SPEEDS as readonly number[]).includes(v) ? (v as Speed) : 5
}

function initialSource(): SourceKind {
  const param = new URLSearchParams(window.location.search).get('source')
  return param === 'contract' || param === 'api' ? param : 'sample'
}

export function SessionProvider({ children, view }: { children: ReactNode; view: View }) {
  const [sourceKind, setSourceKindState] = useState<SourceKind>(initialSource)
  const api = useApiData(sourceKind === 'api')

  const sample = useMemo(() => loadSampleRun(), [])
  const contract = useMemo(() => {
    try {
      return { run: loadContractRun(), error: null }
    } catch (error) {
      return { run: null, error: error instanceof Error ? error.message : 'The contract sample could not be read.' }
    }
  }, [])

  const apiRun = useMemo(() => {
    if (sourceKind !== 'api' || api.eventsStatus !== 'ready' || !api.cameraId) return null
    const meta = api.runs.find((r) => r.run_id === api.runId)
    return meta ? loadApiRun(meta, api.events, api.cameraId) : null
  }, [sourceKind, api.eventsStatus, api.cameraId, api.runs, api.runId, api.events])

  const run = sourceKind === 'sample' ? sample : sourceKind === 'contract' ? contract.run : apiRun
  const loadError =
    sourceKind === 'contract' ? contract.error : sourceKind === 'api' ? (api.runsError ?? api.eventsError) : null

  const runKey = run ? `${run.provenance.kind}:${run.runId}:${run.cameraId}` : `none:${sourceKind}`
  const clock = useRunClock(run?.durationMs ?? 0, runKey, initialSpeed())
  const [summary, setSummary] = useState<boolean>(
    () => isManagerView(view) && !new URLSearchParams(window.location.search).has('t'),
  )
  const summaryActive = summary && sourceKind === 'api' && run !== null && !clock.playing
  const managerAtMs = summaryActive && run ? run.durationMs : clock.atMs

  // ?t=<ms> opens the run paused at an exact playhead (deep links and exact-boundary tests).
  const seekedFor = useRef<string | null>(null)
  const baseSeekRef = clock.seek
  useEffect(() => {
    if (!run || seekedFor.current === runKey) return
    seekedFor.current = runKey
    const url = new URL(window.location.href)
    const raw = url.searchParams.get('t')
    if (raw === null) return
    // Consumed once: a later run or source switch starts from zero as usual.
    url.searchParams.delete('t')
    window.history.replaceState(null, '', url)
    const t = Number(raw)
    if (Number.isInteger(t) && t > 0) baseSeekRef(t)
  }, [run, runKey, baseSeekRef])

  // Local staff interactions and the selection are scoped to this run: state
  // tagged with another run key is simply ignored, so switching runs starts clean.
  const [actionState, setActionState] = useState<{ key: string; list: StaffAction[] }>({ key: runKey, list: [] })
  const actions = useMemo(() => (actionState.key === runKey ? actionState.list : []), [actionState, runKey])
  const updateActions = useCallback(
    (fn: (list: StaffAction[]) => StaffAction[]) =>
      setActionState((s) => ({ key: runKey, list: fn(s.key === runKey ? s.list : []) })),
    [runKey],
  )
  const seq = useRef(0)
  const [selection, setSelection] = useState<{ key: string; tableId: string | null } | null>(null)
  const selectedTableId = selection && selection.key === runKey ? selection.tableId : (run?.focusTableId ?? null)
  const selectTable = useCallback((tableId: string | null) => setSelection({ key: runKey, tableId }), [runKey])

  const act = useCallback(
    (incidentKey: string, kind: StaffActionKind) => {
      seq.current += 1
      const entry: StaffAction = { incidentKey, kind, atMs: clock.atMs, seq: seq.current }
      updateActions((list) => [...list, entry])
    },
    [clock.atMs, updateActions],
  )

  const shared = useSharedStaff({
    enabled: sourceKind === 'api' && run !== null,
    runId: run?.runId ?? null,
    cameraId: run?.cameraId ?? null,
    // The Manager's full-recording summary reads the board at the run end; elsewhere this is the playhead.
    atMs: managerAtMs,
    playing: clock.playing,
    viewKey: view,
  })
  const staffMode: Session['staffMode'] =
    sourceKind !== 'api' || shared.support === 'unsupported' || shared.support === 'error'
      ? 'local'
      : shared.support === 'checking' || shared.support === 'off' || shared.sessionState === 'joining'
        ? 'checking'
        : shared.sessionState === 'active'
          ? 'shared'
          : 'needs-session'
  // Shared mode: only server-confirmed actions enter the projection. Local otherwise.
  const effectiveActions = staffMode === 'shared' ? shared.actions : staffMode === 'local' ? actions : NO_ACTIONS

  // An API that predates Stage 8B.1 has no switch and always verified completions by camera.
  const boardVerification = shared.board ? (shared.board.camera_verification_enabled ?? true) : null
  const cameraVerification =
    staffMode === 'shared' ? (boardVerification ?? shared.apiCameraVerification ?? false) : (shared.apiCameraVerification ?? LOCAL_CAMERA_VERIFICATION)

  const projection = useMemo(() => {
    if (!run) return null
    const known = run.tables.map((t) => ({ runId: t.runId, cameraId: t.cameraId, tableId: t.tableId }))
    return project(run.timeline, clock.atMs, effectiveActions, known, { cameraVerification })
  }, [run, clock.atMs, effectiveActions, cameraVerification])

  const analytics = useAnalyticsSync({
    enabled: sourceKind === 'api' && run !== null,
    runId: run?.runId ?? null,
    cameraId: run?.cameraId ?? null,
    atMs: managerAtMs,
    playing: clock.playing,
    viewKey: view,
    durationMs: run?.durationMs ?? 0,
  })

  const metrics = useMemo(() => {
    if (!run || !projection) return null
    if (sourceKind === 'api') return managerMetricsFromSnapshot(run, analytics.snapshot, analytics.error)
    return computeManagerMetrics(run, projection)
  }, [run, projection, sourceKind, analytics.snapshot, analytics.error])

  const setSourceKind = useCallback((kind: SourceKind) => {
    setSourceKindState(kind)
    const url = new URL(window.location.href)
    if (kind === 'sample') url.searchParams.delete('source')
    else url.searchParams.set('source', kind)
    window.history.replaceState(null, '', url)
  }, [])

  // Seeking backward undoes later local actions; restart clears them all.
  const { restart: baseRestart, seek: baseSeek, atMs } = clock
  const seek = useCallback(
    (runMs: number) => {
      if (runMs < atMs) updateActions((list) => list.filter((a) => a.atMs <= runMs))
      baseSeek(runMs)
    },
    [atMs, baseSeek, updateActions],
  )
  const restart = useCallback(() => {
    baseRestart()
    updateActions(() => [])
  }, [baseRestart, updateActions])
  const sessionClock = useMemo(() => {
    const leave = () => setSummary(false)
    return {
      ...clock,
      seek: (ms: number) => {
        leave()
        seek(ms)
      },
      restart: () => {
        leave()
        restart()
      },
      play: () => {
        leave()
        clock.play()
      },
      toggle: () => {
        leave()
        clock.toggle()
      },
    }
  }, [clock, seek, restart])

  const submitShared = shared.submit
  const sharedAct = useCallback(
    (key: string, kind: StaffActionKind) => {
      if (staffMode === 'local') return act(key, kind)
      if (staffMode !== 'shared') return
      const incidentId = key.split('\u0000')[2]
      if (incidentId) void submitShared(incidentId, kind, clock.atMs)
    },
    [staffMode, act, submitShared, clock.atMs],
  )

  const value: Session = {
    sourceKind,
    setSourceKind,
    api,
    run,
    loadError,
    clock: sessionClock,
    projection,
    metrics,
    actions: effectiveActions,
    act: sharedAct,
    staffMode,
    shared,
    cameraVerification,
    selectedTableId,
    selectTable,
    analytics,
    summary: summaryActive,
    setSummary,
    managerAtMs,
  }
  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>
}

// eslint-disable-next-line react-refresh/only-export-components
export function useSession(): Session {
  const session = useContext(SessionContext)
  if (!session) throw new Error('useSession must be used inside SessionProvider')
  return session
}
