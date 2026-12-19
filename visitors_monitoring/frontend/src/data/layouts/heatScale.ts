/**
 * Heat colour scales and the smoothed display field (Stage 7).
 *
 * Colour: one cold-to-hot ramp whose lightness falls monotonically (pale cool → yellow →
 * orange → red → deep red), so "more" always reads darker, also in greyscale and for
 * colour-blind readers. It is not a rainbow: there is no hue that reads as a category.
 *
 * Field: the API's person-seconds grid is drawn smoothly for reading only. Cells hidden by
 * the counter mask are zeroed BEFORE smoothing (so no staff-side time bleeds onto the
 * customer side), then the grid is bilinearly upsampled and lightly blurred. Totals,
 * cells and every figure come from the API grid, never from the display field.
 */

export type Rgb = readonly [number, number, number]

/** Ramp stops (t, colour); lightness decreases from the first stop to the last. */
export const HEAT_RAMP: readonly (readonly [number, Rgb])[] = [
  [0.0, [237, 245, 251]],
  [0.15, [214, 236, 236]],
  [0.35, [250, 228, 150]],
  [0.55, [246, 170, 92]],
  [0.72, [229, 98, 58]],
  [0.87, [184, 36, 48]],
  [1.0, [110, 14, 40]],
]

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

/** CSS gradient of the ramp for legends. */
export function heatGradientCss(): string {
  return `linear-gradient(90deg, ${HEAT_RAMP.map(([t, c]) => `rgb(${c.join(',')}) ${Math.round(t * 100)}%`).join(', ')})`
}

/** Share of the busiest value on a gentle power curve (long-tailed dwell stays readable). */
export function heatLevel(v: number, max: number): number {
  if (v <= 0 || max <= 0) return 0
  return Math.pow(Math.min(1, v / max), 0.6)
}

/** Opacity of a cell with time (>= 0.04), as in 6D; kept for callers of the cell view. */
export function heatOpacity(v: number, max: number): number {
  if (v <= 0 || max <= 0) return 0
  return Math.round(Math.max(0.04, 0.88 * heatLevel(v, max)) * 1000) / 1000
}

export interface Field {
  width: number
  height: number
  values: Float32Array
  max: number
}

/**
 * Smooth display field: bilinear upsampling of the cell centres by `scale`, then a separable
 * Gaussian blur (sigma in output pixels). `hidden(col,row)` cells are zeroed first.
 */
export function smoothField(
  cells: readonly (readonly number[])[],
  scale: number,
  sigma: number,
  hidden?: (col: number, row: number) => boolean,
): Field {
  const gh = cells.length
  const gw = cells[0]?.length ?? 0
  const width = gw * scale
  const height = gh * scale
  const src = (c: number, r: number) => {
    const cc = Math.min(gw - 1, Math.max(0, c))
    const rr = Math.min(gh - 1, Math.max(0, r))
    return hidden?.(cc, rr) ? 0 : (cells[rr]![cc] ?? 0)
  }
  const up = new Float32Array(width * height)
  for (let y = 0; y < height; y += 1) {
    const gy = (y + 0.5) / scale - 0.5
    const r0 = Math.floor(gy)
    const fy = gy - r0
    for (let x = 0; x < width; x += 1) {
      const gx = (x + 0.5) / scale - 0.5
      const c0 = Math.floor(gx)
      const fx = gx - c0
      const top = src(c0, r0) * (1 - fx) + src(c0 + 1, r0) * fx
      const bottom = src(c0, r0 + 1) * (1 - fx) + src(c0 + 1, r0 + 1) * fx
      up[y * width + x] = top * (1 - fy) + bottom * fy
    }
  }
  const values = sigma > 0 ? blur(up, width, height, sigma) : up
  let max = 0
  for (const v of values) if (v > max) max = v
  return { width, height, values, max }
}

function blur(input: Float32Array, w: number, h: number, sigma: number): Float32Array {
  const radius = Math.ceil(sigma * 2.5)
  const kernel: number[] = []
  let sum = 0
  for (let i = -radius; i <= radius; i += 1) {
    const k = Math.exp(-(i * i) / (2 * sigma * sigma))
    kernel.push(k)
    sum += k
  }
  const norm = kernel.map((k) => k / sum)
  const tmp = new Float32Array(w * h)
  const out = new Float32Array(w * h)
  for (let y = 0; y < h; y += 1) {
    for (let x = 0; x < w; x += 1) {
      let acc = 0
      for (let i = -radius; i <= radius; i += 1) acc += input[y * w + Math.min(w - 1, Math.max(0, x + i))]! * norm[i + radius]!
      tmp[y * w + x] = acc
    }
  }
  for (let y = 0; y < h; y += 1) {
    for (let x = 0; x < w; x += 1) {
      let acc = 0
      for (let i = -radius; i <= radius; i += 1) acc += tmp[Math.min(h - 1, Math.max(0, y + i)) * w + x]! * norm[i + radius]!
      out[y * w + x] = acc
    }
  }
  return out
}

/** RGBA pixels of a field: transparent below 2 % of the peak, then the ramp with rising opacity. */
export function fieldPixels(field: Field): Uint8ClampedArray<ArrayBuffer> {
  const px = new Uint8ClampedArray(new ArrayBuffer(field.width * field.height * 4))
  if (field.max <= 0) return px
  for (let i = 0; i < field.values.length; i += 1) {
    const share = field.values[i]! / field.max
    if (share < 0.02) continue
    const t = Math.pow(share, 0.6)
    const [r, g, b] = heatRgb(0.12 + 0.88 * t)
    px[i * 4] = r
    px[i * 4 + 1] = g
    px[i * 4 + 2] = b
    px[i * 4 + 3] = Math.round(255 * Math.min(0.9, 0.25 + 0.7 * t))
  }
  return px
}
