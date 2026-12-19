import { useEffect, useState } from 'react'
import { ApiError } from './client'
import { fetchHeatmap, type Heatmap } from './analytics'

export interface HeatmapState {
  status: 'off' | 'loading' | 'ready' | 'error'
  heatmap: Heatmap | null
  asOfMs: number | null
  error: string | null
}

/**
 * Fetches the heatmap at exactly the instant of the accepted analytics snapshot, so it
 * follows the same cadence and never runs ahead of the playhead. Stale replies are dropped.
 */
export function useHeatmap(enabled: boolean, runId: string | null, cameraId: string | null, asOfMs: number | null): HeatmapState {
  const [state, setState] = useState<HeatmapState>({ status: 'off', heatmap: null, asOfMs: null, error: null })
  useEffect(() => {
    if (!enabled || !runId || !cameraId || asOfMs === null) {
      setState({ status: 'off', heatmap: null, asOfMs: null, error: null })
      return
    }
    const controller = new AbortController()
    setState((s) => ({ ...s, status: 'loading' }))
    fetchHeatmap({ runId, cameraId, asOfMs }, { signal: controller.signal })
      .then((h) => {
        if (controller.signal.aborted) return
        if (h.run_id !== runId || h.included_until_ms > asOfMs) return
        setState({ status: 'ready', heatmap: h, asOfMs, error: null })
      })
      .catch((e: unknown) => {
        if (controller.signal.aborted || (e instanceof ApiError && e.kind === 'aborted')) return
        setState({ status: 'error', heatmap: null, asOfMs, error: e instanceof Error ? e.message : 'Heatmap request failed.' })
      })
    return () => controller.abort()
  }, [enabled, runId, cameraId, asOfMs])
  return state
}
