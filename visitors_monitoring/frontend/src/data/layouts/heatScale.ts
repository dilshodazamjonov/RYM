/**
 * Heat colour scale: the brand teal, opacity rising with the cell's share of the busiest cell
 * (power 0.6 spreads long-tailed dwell). Cells with any time stay faintly visible (>= 0.04).
 */
export function heatOpacity(v: number, max: number): number {
  if (v <= 0 || max <= 0) return 0
  return Math.round(Math.max(0.04, 0.88 * Math.pow(Math.min(1, v / max), 0.6)) * 1000) / 1000
}
