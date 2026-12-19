import { useCallback, useEffect, useRef, useState } from 'react'
import { ApiError } from './client'
import { chooseBucket, fetchSnapshot, snapshotKey, type AnalyticsSnapshot } from './analytics'

export type SyncStatus = 'idle' | 'syncing' | 'ready' | 'error'

export interface AnalyticsSync {
  status: SyncStatus
  /** Latest accepted snapshot for the current run and camera, never ahead of the playhead. */
  snapshot: AnalyticsSnapshot | null
  error: string | null
  requests: number
  refresh: () => void
}

/** Playback reconciliation interval (docs/analytics.md: every 1–2 s, never per frame). */
export const PLAYBACK_SYNC_MS = 1500
const SEEK_DEBOUNCE_MS = 120

interface Args {
  enabled: boolean
  runId: string | null
  cameraId: string | null
  atMs: number
  playing: boolean
  /** Changing this (e.g. the current view) triggers a fresh snapshot. */
  viewKey: string
  /** Run timeline length, used to choose the chart bucket. */
  durationMs: number
}

/**
 * Keeps one verified backend snapshot in step with the shared run clock.
 * Fetches on run/camera change, seek, pause and view change, and every
 * PLAYBACK_SYNC_MS while playing. The previous request is aborted whenever a
 * new one starts, and any response that is not the latest is ignored.
 */
export function useAnalyticsSync({ enabled, runId, cameraId, atMs, playing, viewKey, durationMs }: Args): AnalyticsSync {
  const bucketMs = chooseBucket(durationMs)
  const key = enabled && runId && cameraId ? snapshotKey(runId, cameraId) : null
  const [snapshot, setSnapshot] = useState<AnalyticsSnapshot | null>(null)
  const [status, setStatus] = useState<SyncStatus>('idle')
  const [error, setError] = useState<string | null>(null)
  const [requests, setRequests] = useState(0)
  const seq = useRef(0)
  const inflight = useRef<AbortController | null>(null)
  const atRef = useRef(atMs)
  atRef.current = atMs

  const run = useCallback(() => {
    if (!key || !runId || !cameraId) return
    inflight.current?.abort()
    const controller = new AbortController()
    inflight.current = controller
    const mySeq = ++seq.current
    const asOfMs = atRef.current
    setStatus('syncing')
    setRequests((n) => n + 1)
    fetchSnapshot({ runId, cameraId, asOfMs, bucketMs }, { signal: controller.signal })
      .then((snap) => {
        if (mySeq !== seq.current || controller.signal.aborted) return
        // Never show an aggregate from after the playhead (e.g. a late reply after a rewind).
        if (snap.asOfMs > atRef.current) return
        setSnapshot(snap)
        setError(null)
        setStatus('ready')
      })
      .catch((e: unknown) => {
        if (mySeq !== seq.current || controller.signal.aborted || (e instanceof ApiError && e.kind === 'aborted')) return
        setError(e instanceof Error ? e.message : 'Analytics request failed.')
        setStatus('error')
      })
  }, [key, runId, cameraId, bucketMs])

  // New run or camera: drop everything from the previous scope immediately.
  useEffect(() => {
    inflight.current?.abort()
    seq.current += 1
    setSnapshot(null)
    setError(null)
    setStatus(key ? 'syncing' : 'idle')
    if (key) run()
    return () => inflight.current?.abort()
  }, [key, run])

  // View change and pause: refresh at the current playhead.
  const first = useRef(true)
  useEffect(() => {
    if (first.current) {
      first.current = false
      return
    }
    if (!playing) run()
  }, [viewKey, playing, run])

  // Seek while paused: debounce so rapid seeks collapse into one request.
  useEffect(() => {
    if (playing || !key) return
    const id = window.setTimeout(run, SEEK_DEBOUNCE_MS)
    return () => window.clearTimeout(id)
  }, [atMs, playing, key, run])

  // During playback: a slow, fixed cadence.
  useEffect(() => {
    if (!playing || !key) return
    const id = window.setInterval(run, PLAYBACK_SYNC_MS)
    return () => window.clearInterval(id)
  }, [playing, key, run])

  // A rewind below the accepted snapshot hides it until the new one arrives.
  const visible = snapshot && snapshot.key === key && snapshot.asOfMs <= atMs ? snapshot : null
  return { status, snapshot: visible, error, requests, refresh: run }
}
