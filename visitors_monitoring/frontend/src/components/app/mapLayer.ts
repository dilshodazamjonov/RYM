import { useCallback, useState } from 'react'

/** Café map views: Time spent (default), Visits by area ('traffic'), Camera. */
export type MapLayer = 'traffic' | 'time' | 'camera'
export type Focus = 'entries' | 'counter' | null

export const DEFAULT_MAP_LAYER: MapLayer = 'time'

/**
 * URL value → view. Without a value the map opens on Time spent. Earlier links keep working:
 * `heatmap` (6D) opens Time spent, `layout` (6D) and `traffic` (Stage 7) open Visits by area.
 */
export function parseMapLayer(value: string | null): MapLayer {
  if (value === 'camera') return 'camera'
  if (value === 'traffic' || value === 'layout') return 'traffic'
  return 'time'
}

/** View → URL value: null for the default (no parameter), else an explicit value that survives reloads. */
export function mapLayerParam(layer: MapLayer): string | null {
  return layer === DEFAULT_MAP_LAYER ? null : layer
}

/**
 * The café map view, kept in the `layer` URL parameter so Manager and Replay share it and a
 * reload keeps it. Only that parameter is touched: playhead (t), session, run and hash stay.
 */
export function useMapLayer(): [MapLayer, (l: MapLayer) => void] {
  const [layer, setLayer] = useState<MapLayer>(() => parseMapLayer(new URLSearchParams(window.location.search).get('layer')))
  const set = useCallback((l: MapLayer) => {
    const url = new URL(window.location.href)
    const value = mapLayerParam(l)
    if (value === null) url.searchParams.delete('layer')
    else url.searchParams.set('layer', value)
    window.history.replaceState(window.history.state, '', url)
    setLayer(l)
  }, [])
  return [layer, set]
}
