/**
 * Approximate layout of the VISIBLE part of camera G421, drawn in the camera's own
 * perspective: normalised image coordinates, origin top-left, x to the right, y down,
 * on the 1920×1072 frame. The API heatmap grid uses exactly this space, so the drawing
 * and the heat layer line up without any warping.
 *
 * - Gate and zones are copied from the run's layout config
 *   (config/cameras/visitor_events/experimental/G421.R_recommended.json, identical to the
 *   reviewed draft config/cameras/drafts/G421_geometry.json); tests/unit/layout.test.ts
 *   checks them against the files.
 * - The rectangles (service counter, lounge, seating, coffee station) were placed by hand
 *   on representative frames of the café recordings (MEVA G421). They mark approximate
 *   locations, not measured geometry.
 *
 * Only layout and labels live here: no counts, statuses or colours that depend on data.
 */

export type Pt = readonly [number, number]

/** Axis-aligned rectangle in normalised image coordinates (x0 < x1, y0 < y1). */
export interface Rect {
  x0: number
  y0: number
  x1: number
  y1: number
}

export type AreaId = 'lounge' | 'seating' | 'coffee'

export interface CafeLayout {
  id: string
  cameraId: string
  frame: { width: number; height: number }
  /** Config files whose geometry this drawing matches (basename). */
  configs: readonly string[]
  /** Counting gate (from the config): the monitored right glass entrance. */
  entrance: { threshold: readonly [Pt, Pt]; interior: readonly [Pt, Pt] }
  /** Customer-side service area (config zone "counter"): where counter visits are measured. */
  serviceArea: readonly Pt[]
  /** Area hidden by the sign in the foreground (config zone "sign"); listed in Details only. */
  blocked: readonly Pt[]
  /**
   * Service counter with the staff side behind it, attached to the left and bottom edges of the
   * frame. Its right edge is the customer side. Drawn solid; heat cells whose centre lies inside
   * are hidden in the drawing only (the data and every total are unchanged).
   */
  counter: Rect
  /** Simple rectangles for the other physical areas, with a callout label above each. */
  areas: readonly { id: AreaId; label: string; rect: Rect; callout: Pt }[]
  /** Callout position of the entrance label (its leader line ends at the gate's midpoint). */
  entranceCallout: Pt
}

export const G421_LAYOUT: CafeLayout = {
  id: 'G421',
  cameraId: 'G421',
  frame: { width: 1920, height: 1072 },
  configs: ['G421.R_recommended.json', 'G421.json', 'G421_geometry.json'],
  entrance: {
    threshold: [
      [0.653, 0.402],
      [0.809, 0.489],
    ],
    interior: [
      [0.601, 0.47],
      [0.773, 0.563],
    ],
  },
  serviceArea: [
    [0.181, 0.767],
    [0.282, 0.739],
    [0.325, 1.0],
    [0.205, 1.0],
  ],
  blocked: [
    [0.453, 1.0],
    [0.464, 0.839],
    [0.694, 0.77],
    [0.646, 1.0],
  ],
  // Right edge = the left edge of the customer service area (0.181 in the config); top = where
  // the desk's customer-facing front begins in the frames.
  counter: { x0: 0, y0: 0.6, x1: 0.18, y1: 1 },
  areas: [
    { id: 'lounge', label: 'Lounge', rect: { x0: 0.07, y0: 0.3, x1: 0.29, y1: 0.47 }, callout: [0.18, 0.14] },
    { id: 'seating', label: 'Seating', rect: { x0: 0.3, y0: 0.36, x1: 0.53, y1: 0.6 }, callout: [0.415, 0.2] },
    { id: 'coffee', label: 'Coffee station', rect: { x0: 0.7, y0: 0.62, x1: 1, y1: 1 }, callout: [0.86, 0.53] },
  ],
  entranceCallout: [0.76, 0.27],
}

/** True when the heat cell's centre lies inside the counter rectangle (drawing mask only). */
export function maskedByCounter(layout: CafeLayout, col: number, row: number, gridW: number, gridH: number): boolean {
  const cx = (col + 0.5) / gridW
  const cy = (row + 0.5) / gridH
  const r = layout.counter
  return cx >= r.x0 && cx < r.x1 && cy >= r.y0 && cy < r.y1
}

/** Counts what the counter mask hides, for Details: cells with time and their person-seconds. */
export function counterMaskSummary(layout: CafeLayout, cells: number[][]): { cells: number; personSeconds: number } {
  const gridH = cells.length
  let n = 0
  let sum = 0
  cells.forEach((row, r) =>
    row.forEach((v, c) => {
      if (v > 0 && maskedByCounter(layout, c, r, row.length, gridH)) {
        n += 1
        sum += v
      }
    }),
  )
  return { cells: n, personSeconds: Math.round(sum * 10) / 10 }
}

function basename(p: string | null | undefined): string | null {
  return p ? (p.split('/').pop() ?? null) : null
}

/**
 * The café layout for a run and camera, or null. It is used only for camera G421 when the
 * run declares this layout and, when the API names the heatmap's config, that config is one
 * whose geometry the drawing was checked against. Never for hall, G420 or synthetic cameras.
 */
export function layoutFor(layoutId: string | undefined, cameraId: string | null | undefined, configPath?: string | null): CafeLayout | null {
  if (layoutId !== G421_LAYOUT.id || cameraId !== G421_LAYOUT.cameraId) return null
  const name = basename(configPath)
  if (name && !G421_LAYOUT.configs.includes(name)) return null
  return G421_LAYOUT
}

/** API zone ids drawn on the café map (the queue zone is a diagnostic and stays in Details). */
export type TrafficZoneId = 'counter' | 'tables' | 'lounge' | 'coffee'

export interface TrafficArea {
  zoneId: TrafficZoneId
  label: string
  rect: Rect
}

/** Axis-aligned bounding box of a polygon (used for the counter's customer-side area). */
export function boundingRect(points: readonly Pt[]): Rect {
  const xs = points.map((p) => p[0])
  const ys = points.map((p) => p[1])
  return { x0: Math.min(...xs), y0: Math.min(...ys), x1: Math.max(...xs), y1: Math.max(...ys) }
}

/**
 * The areas of the Traffic view, each tied to the API zone it reports: the hand-placed
 * rectangles for lounge, seating and coffee station, and for the counter the bounding box of
 * the config's customer-side service area (where counter visits are measured).
 */
export function trafficAreas(layout: CafeLayout): TrafficArea[] {
  const area = (id: AreaId) => layout.areas.find((a) => a.id === id)!
  return [
    { zoneId: 'counter', label: 'Service counter', rect: boundingRect(layout.serviceArea) },
    { zoneId: 'tables', label: area('seating').label, rect: area('seating').rect },
    { zoneId: 'lounge', label: area('lounge').label, rect: area('lounge').rect },
    { zoneId: 'coffee', label: area('coffee').label, rect: area('coffee').rect },
  ]
}
