/** Café map views: Traffic (default), Time spent, Camera. */
export type MapLayer = 'traffic' | 'time' | 'camera'
export type Focus = 'entries' | 'counter' | null

/** URL value → view. Earlier links keep working: `heatmap` opens Time spent, `layout` opens Traffic. */
export function parseMapLayer(value: string | null): MapLayer {
  if (value === 'camera') return 'camera'
  if (value === 'time' || value === 'heatmap') return 'time'
  return 'traffic'
}
