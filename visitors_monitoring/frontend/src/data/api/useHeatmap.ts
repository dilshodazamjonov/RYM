import { useEffect, useState } from 'react'
import { ApiError } from './client'
import { fetchHeatmap, fetchJourneys, type Heatmap, type Journeys } from './analytics'

export interface HeatmapState {
  status: 'off' | 'loading' | 'ready' | 'error'
  heatmap: Heatmap | null
  /** Zone stays at the same instant (Stage 7 Traffic view); null if that request failed. */
  journeys: Journeys | null
  journeysError: string | null
  asOfMs: number | null
  error: string | null
}

const OFF: HeatmapState = { status: 'off', heatmap: null, journeys: null, journeysError: null, asOfMs: null, error: null }

/**
 * Fetches the heatmap and the zone stays at exactly the instant of the accepted analytics
 * snapshot, so both follow the same cadence and never run ahead of the playhead. Stale
 * replies are dropped. A failed zone request leaves the heatmap usable (and vice versa).
 */
export function useHeatmap(enabled: boolean, runId: string | null, cameraId: string | null, asOfMs: number | null): HeatmapState {
  const [state, setState] = useState<HeatmapState>(OFF)
  useEffect(() => {
    if (!enabled || !runId || !cameraId || asOfMs === null) {
      setState(OFF)
      return
    }
    const controller = new AbortController()
    const scope = { runId, cameraId, asOfMs }
    setState((s) => ({ ...s, status: 'loading' }))
    const settle = <T,>(p: Promise<T>, what: string) =>
      p.then(
        (value) => ({ value, error: null as string | null }),
        (e: unknown) => ({ value: null, error: e instanceof ApiError && e.kind === 'aborted' ? null : e instanceof Error ? e.message : `${what} request failed.` }),
      )
    void Promise.all([settle(fetchHeatmap(scope, { signal: controller.signal }), 'Heatmap'), settle(fetchJourneys(scope, { signal: controller.signal }), 'Zone visits')]).then(
      ([h, z]) => {
        if (controller.signal.aborted) return
        const heatmap = h.value && h.value.run_id === runId && h.value.included_until_ms <= asOfMs ? h.value : null
        const journeys = z.value && z.value.run_id === runId && z.value.timeline.as_of_ms <= asOfMs ? z.value : null
        if (!heatmap && !journeys && !h.error && !z.error) return // stale replies only
        setState({
          status: heatmap || journeys ? 'ready' : 'error',
          heatmap,
          journeys,
          journeysError: z.error,
          asOfMs,
          error: h.error,
        })
      },
    )
    return () => controller.abort()
  }, [enabled, runId, cameraId, asOfMs])
  return state
}
