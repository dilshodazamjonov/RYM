/**
 * Heat colour scale and the Time spent cell grid (Stage 8D).
 *
 * Colour: one ramp whose lightness falls monotonically, white → pale yellow → amber → orange →
 * red → deep red, so "more" always reads darker, also in greyscale. It is not a rainbow: no hue
 * reads as a category. The legend is drawn from the same stops, so it matches the cells exactly.
 *
 * Time spent: every API cell is drawn as its own sharp rectangle, on the API's own grid
 * (normally 32 × 18). No smoothing, blur, interpolation or cut-off: a cell with any time is
 * coloured, a cell with none is white. A cell the API did not provide (or an invalid value) is
 * "missing", which is drawn differently from zero. Totals come from the API cells.
 */

export type Rgb = readonly [number, number, number]

/** Ramp stops (t, colour); lightness decreases from the first stop to the last. */
export const HEAT_RAMP: readonly (readonly [number, Rgb])[] = [
  [0.0, [255, 255, 255]], // white: no time
  [0.08, [255, 244, 184]], // pale yellow: the least time measured
  [0.3, [254, 200, 84]], // amber
  [0.52, [246, 134, 46]], // orange
  [0.74, [214, 48, 39]], // red
  [1.0, [122, 4, 26]], // deep red: the most time
]

/** Where the smallest positive value sits on the ramp (pale yellow, never white). */
export const POSITIVE_FLOOR = HEAT_RAMP[1]![0]

/** Power applied to a cell's share of the busiest cell: spreads long-tailed dwell (as in 6D). */
export const HEAT_GAMMA = 0.6

export function heatRgb(t: number): Rgb {
  const x = Math.min(1, Math.max(0, t))
  for (let i = 1; i < HEAT_RAMP.length; i += 1) {
    const [t1, c1] = HEAT_RAMP[i]!
    const [t0, c0] = HEAT_RAMP[i - 1]!
    if (x <= t1) {
      const f = (x - t0) / (t1 - t0)
      return [0, 1, 2].map((k) => Math.round(c0[k]! + (c1[k]! - c0[k]!) * f)) as unknown as Rgb
    }
  }
  return HEAT_RAMP[HEAT_RAMP.length - 1]![1]
}

export const heatCss = (t: number, alpha = 1): string => {
  const [r, g, b] = heatRgb(t)
  return alpha >= 1 ? `rgb(${r},${g},${b})` : `rgba(${r},${g},${b},${alpha})`
}

/** CSS gradient of the ramp for legends (the same stops the cells use). */
export function heatGradientCss(): string {
  return `linear-gradient(90deg, ${HEAT_RAMP.map(([t, c]) => `rgb(${c.join(',')}) ${Math.round(t * 100)}%`).join(', ')})`
}

/** Share of the busiest value on a gentle power curve (long-tailed dwell stays readable). */
export function heatLevel(v: number, max: number): number {
  if (v <= 0 || max <= 0) return 0
  return Math.pow(Math.min(1, v / max), HEAT_GAMMA)
}

/**
 * Position of a cell value on the ramp: 0 (white) for zero, otherwise from POSITIVE_FLOOR (pale
 * yellow) for the smallest time up to 1 (deep red) for the busiest drawn cell. Monotonic.
 */
export function cellLevel(v: number, max: number): number {
  if (!(v > 0) || !(max > 0)) return 0
  return POSITIVE_FLOOR + (1 - POSITIVE_FLOOR) * heatLevel(v, max)
}

/** Opacity of a cell with time (>= 0.04), as in 6D; kept for callers of the cell view. */
export function heatOpacity(v: number, max: number): number {
  if (v <= 0 || max <= 0) return 0
  return Math.round(Math.max(0.04, 0.88 * heatLevel(v, max)) * 1000) / 1000
}

export type CellState = 'heat' | 'zero' | 'missing' | 'hidden'

export interface GridCell {
  col: number
  row: number
  /** Person-seconds from the API; null when the API did not provide a valid value. */
  value: number | null
  state: CellState
  /** Ramp position (0 for zero, missing and hidden cells). */
  level: number
}

export interface TimeGrid {
  width: number
  height: number
  cells: GridCell[]
  /** Busiest drawn cell (the deep-red end of the scale). */
  max: number
  /** Sum of every valid API cell, drawn or hidden. Equals the API total. */
  total: number
  /** Sum of the drawn cells (total minus what the drawing mask hides). */
  drawnTotal: number
  hiddenTotal: number
  counts: Record<CellState, number>
}

const round1 = (v: number) => Math.round(v * 10) / 10

/**
 * The Time spent grid exactly as the API returned it, `grid.width` × `grid.height` cells.
 * `hidden(col,row)` marks cells covered by the drawing mask (the staff side of the counter):
 * they are not drawn but still count in `total`. Nothing is moved, spread or invented.
 */
export function timeGrid(
  heat: { grid: { width: number; height: number }; cells: readonly (readonly number[])[] },
  hidden?: (col: number, row: number) => boolean,
): TimeGrid {
  const { width, height } = heat.grid
  const cells: GridCell[] = []
  let max = 0
  let total = 0
  let hiddenTotal = 0
  for (let row = 0; row < height; row += 1) {
    for (let col = 0; col < width; col += 1) {
      const raw = heat.cells[row]?.[col]
      const value = typeof raw === 'number' && Number.isFinite(raw) && raw >= 0 ? raw : null
      let state: CellState
      if (value === null) state = 'missing'
      else if (hidden?.(col, row)) state = 'hidden'
      else state = value > 0 ? 'heat' : 'zero'
      if (value !== null) total += value
      if (state === 'hidden') hiddenTotal += value!
      if (state === 'heat' && value! > max) max = value!
      cells.push({ col, row, value, state, level: 0 })
    }
  }
  const counts: Record<CellState, number> = { heat: 0, zero: 0, missing: 0, hidden: 0 }
  for (const c of cells) {
    counts[c.state] += 1
    if (c.state === 'heat') c.level = cellLevel(c.value!, max)
  }
  return { width, height, cells, max, total: round1(total), drawnTotal: round1(total - hiddenTotal), hiddenTotal: round1(hiddenTotal), counts }
}
