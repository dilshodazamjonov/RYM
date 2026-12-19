import { useCallback, useEffect, useState } from 'react'
import type { OperationalEvent } from '@/domain/events'
import { ApiError, fetchRunEvents, fetchRuns, type ApiRun } from './client'
import { defaultCamera } from './apiRun'
import { catalogEntry } from './catalog'

export type LoadStatus = 'idle' | 'loading' | 'ready' | 'error'

export interface ApiData {
  runsStatus: LoadStatus
  runs: ApiRun[]
  runsError: string | null
  runId: string | null
  selectRun: (runId: string) => void
  eventsStatus: LoadStatus
  events: OperationalEvent[]
  eventsError: string | null
  pages: number
  cameraId: string | null
  selectCamera: (cameraId: string) => void
  retry: () => void
}

function urlParam(name: string): string | null {
  return new URLSearchParams(window.location.search).get(name)
}

function setUrlParam(name: string, value: string | null): void {
  const url = new URL(window.location.href)
  if (value) url.searchParams.set(name, value)
  else url.searchParams.delete(name)
  window.history.replaceState(null, '', url)
}

function missingRunHint(runId: string): string {
  const entry = catalogEntry(runId)
  if (entry && !entry.synthetic)
    return 'It is a recorded run whose exports stay on the presentation machine (start the stack with RYM_STACK_MODE=presentation there). Choose another run; nothing is substituted.'
  return 'Choose another run; nothing is substituted.'
}

function message(error: unknown): string {
  return error instanceof ApiError || error instanceof Error ? error.message : 'Unexpected error while reading the API.'
}

/**
 * Read-only API state. Requests for a previous run are aborted when the
 * selection changes, so a slow stale response can never overwrite a newer one.
 */
export function useApiData(enabled: boolean): ApiData {
  const [attempt, setAttempt] = useState(0)
  const [runsStatus, setRunsStatus] = useState<LoadStatus>('idle')
  const [runs, setRuns] = useState<ApiRun[]>([])
  const [runsError, setRunsError] = useState<string | null>(null)
  const [runId, setRunId] = useState<string | null>(() => urlParam('run'))
  const [eventsStatus, setEventsStatus] = useState<LoadStatus>('idle')
  const [events, setEvents] = useState<OperationalEvent[]>([])
  const [eventsError, setEventsError] = useState<string | null>(null)
  const [pages, setPages] = useState(0)
  const [cameraId, setCameraId] = useState<string | null>(null)

  useEffect(() => {
    if (!enabled) return
    const controller = new AbortController()
    setRunsStatus('loading')
    setRunsError(null)
    fetchRuns({ signal: controller.signal })
      .then((list) => {
        if (controller.signal.aborted) return
        setRuns(list)
        setRunsStatus('ready')
        // A requested run that this API does not have stays selected and is reported as
        // missing; it is never silently replaced by another (possibly synthetic) run.
        setRunId((current) => current ?? list[0]?.run_id ?? null)
      })
      .catch((error: unknown) => {
        if (controller.signal.aborted || (error instanceof ApiError && error.kind === 'aborted')) return
        setRunsError(message(error))
        setRunsStatus('error')
      })
    return () => controller.abort()
  }, [enabled, attempt])

  useEffect(() => {
    if (!enabled || !runId || runsStatus !== 'ready') return
    if (!runs.some((r) => r.run_id === runId)) {
      setEvents([])
      setCameraId(null)
      setEventsError(`Run ${runId} is not in this API's database. ${missingRunHint(runId)}`)
      setEventsStatus('error')
      return
    }
    const controller = new AbortController()
    setEventsStatus('loading')
    setEventsError(null)
    setEvents([])
    fetchRunEvents(runId, { signal: controller.signal })
      .then((result) => {
        if (controller.signal.aborted) return
        setEvents(result.events)
        setPages(result.pages)
        const requested = urlParam('camera')
        setCameraId(requested && result.events.some((e) => e.camera_id === requested) ? requested : defaultCamera(result.events))
        setEventsStatus('ready')
      })
      .catch((error: unknown) => {
        if (controller.signal.aborted || (error instanceof ApiError && error.kind === 'aborted')) return
        setEventsError(message(error))
        setEventsStatus('error')
      })
    return () => controller.abort()
  }, [enabled, runId, runs, runsStatus, attempt])

  const retry = useCallback(() => setAttempt((a) => a + 1), [])
  const selectRun = useCallback((id: string) => {
    setUrlParam('run', id)
    setUrlParam('camera', null)
    setCameraId(null)
    setRunId(id)
  }, [])
  const selectCamera = useCallback((id: string) => {
    setUrlParam('camera', id)
    setCameraId(id)
  }, [])

  return {
    runsStatus,
    runs,
    runsError,
    runId,
    selectRun,
    eventsStatus,
    events,
    eventsError,
    pages,
    cameraId,
    selectCamera,
    retry,
  }
}
