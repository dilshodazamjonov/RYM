/**
 * Stage 8D café heatmap: Time spent is the default view and is drawn as the API's own grid, one
 * sharp cell per API cell, on one white → deep red scale that the legend shares.
 *
 * Data: `tests/fixtures/cafe8d/d_heatmap_full.json` is REAL API output for run D (Stage 4C
 * pipeline D export, whole recording), trimmed to the fields the map uses. Small hand-written
 * grids below are labelled as synthetic.
 */
import { readFileSync } from 'node:fs'
import path from 'node:path'
import { describe, expect, it } from 'vitest'
import { DEFAULT_MAP_LAYER, mapLayerParam, parseMapLayer, type MapLayer } from '@/components/app/mapLayer'
import { G421_LAYOUT, maskedByCounter } from '@/data/layouts/g421'
import { HEAT_RAMP, POSITIVE_FLOOR, cellLevel, heatCss, heatGradientCss, heatRgb, timeGrid } from '@/data/layouts/heatScale'

interface Fixture {
  run_id: string
  grid: { width: number; height: number }
  cells: number[][]
  total_person_seconds: number
  max_cell_person_seconds: number
}
const D_HEAT = JSON.parse(readFileSync(path.resolve(import.meta.dirname, '../fixtures/cafe8d/d_heatmap_full.json'), 'utf8')) as Fixture
const mask = (w: number, h: number) => (c: number, r: number) => maskedByCounter(G421_LAYOUT, c, r, w, h)

describe('map view and URL', () => {
  it('opens on Time spent without a parameter', () => {
    expect(DEFAULT_MAP_LAYER).toBe('time')
    expect(parseMapLayer(null)).toBe('time')
    expect(parseMapLayer('')).toBe('time')
    expect(parseMapLayer('nonsense')).toBe('time')
  })

  it('keeps explicit and legacy links', () => {
    expect(parseMapLayer('traffic')).toBe('traffic') // Stage 7 explicit Visits by area
    expect(parseMapLayer('layout')).toBe('traffic') // 6D layout
    expect(parseMapLayer('heatmap')).toBe('time') // 6D heatmap
    expect(parseMapLayer('time')).toBe('time')
    expect(parseMapLayer('camera')).toBe('camera')
  })

  it('writes an explicit value for every non-default view, so a reload keeps it', () => {
    const views: MapLayer[] = ['time', 'traffic', 'camera']
    expect(views.map(mapLayerParam)).toEqual([null, 'traffic', 'camera'])
    for (const v of views) expect(parseMapLayer(mapLayerParam(v))).toBe(v)
  })
})

describe('one scale for cells and legend', () => {
  it('runs white → pale yellow → amber → orange → red → deep red', () => {
    expect(HEAT_RAMP.map(([, c]) => c)).toEqual([
      [255, 255, 255],
      [255, 244, 184],
      [254, 200, 84],
      [246, 134, 46],
      [214, 48, 39],
      [122, 4, 26],
    ])
    const ts = HEAT_RAMP.map(([t]) => t)
    expect(ts[0]).toBe(0)
    expect(ts.at(-1)).toBe(1)
    for (let i = 1; i < ts.length; i += 1) expect(ts[i]!).toBeGreaterThan(ts[i - 1]!)
  })

  it('the legend gradient is built from the same stops, white to deep red', () => {
    const css = heatGradientCss()
    for (const [t, c] of HEAT_RAMP) expect(css).toContain(`rgb(${c.join(',')}) ${Math.round(t * 100)}%`)
    expect(css.startsWith('linear-gradient(90deg, rgb(255,255,255) 0%')).toBe(true)
    expect(css.endsWith('rgb(122,4,26) 100%)')).toBe(true)
  })

  it('zero is white; any time at all is visibly coloured (no cut-off); more is never lighter', () => {
    expect(cellLevel(0, 100)).toBe(0)
    expect(heatCss(cellLevel(0, 100))).toBe('rgb(255,255,255)')
    // Synthetic: a tiny value against a large peak still gets pale yellow, never white.
    expect(cellLevel(0.01, 1000)).toBeGreaterThanOrEqual(POSITIVE_FLOOR)
    expect(heatRgb(cellLevel(0.01, 1000))).not.toEqual([255, 255, 255])
    expect(cellLevel(1000, 1000)).toBe(1)
    expect(heatCss(cellLevel(1000, 1000))).toBe('rgb(122,4,26)')
    let prev = 0
    for (let v = 0.5; v <= 1000; v *= 1.7) {
      const l = cellLevel(v, 1000)
      expect(l).toBeGreaterThan(prev)
      prev = l
    }
  })
})

describe('time grid (synthetic cases)', () => {
  it('uses the grid size the API returned, not a fixed 32 × 18', () => {
    const g = timeGrid({ grid: { width: 4, height: 3 }, cells: [[0, 1, 2, 3], [0, 0, 0, 0], [5, 0, 0, 0]] })
    expect([g.width, g.height, g.cells.length]).toEqual([4, 3, 12])
    expect(g.counts).toEqual({ heat: 4, zero: 8, missing: 0, hidden: 0 })
    expect(g.max).toBe(5)
    expect(g.total).toBe(11)
  })

  it('missing data is not zero: absent, invalid or negative values are marked missing', () => {
    const g = timeGrid({ grid: { width: 3, height: 3 }, cells: [[0, 2, Number.NaN], [1], [-1, 0, Infinity]] })
    const at = (c: number, r: number) => g.cells.find((x) => x.col === c && x.row === r)!
    expect(at(0, 0).state).toBe('zero')
    expect(at(1, 0).state).toBe('heat')
    expect(at(2, 0)).toMatchObject({ state: 'missing', value: null, level: 0 })
    expect(at(1, 1)).toMatchObject({ state: 'missing', value: null }) // short row
    expect(at(2, 1).state).toBe('missing')
    expect(at(0, 2).state).toBe('missing')
    expect(at(2, 2).state).toBe('missing')
    expect(g.counts).toEqual({ heat: 2, zero: 2, missing: 5, hidden: 0 })
    expect(g.total).toBe(3) // missing cells add nothing
  })

  it('never moves time: each coloured cell is exactly an API cell with that value', () => {
    const cells = [
      [0, 7, 0],
      [0, 0, 0],
      [3, 0, 0],
    ]
    const g = timeGrid({ grid: { width: 3, height: 3 }, cells })
    for (const c of g.cells) expect(c.value).toBe(cells[c.row]![c.col])
    expect(g.cells.filter((c) => c.state === 'heat').map((c) => [c.col, c.row])).toEqual([
      [1, 0],
      [0, 2],
    ])
  })
})

describe('time grid on the REAL run D heatmap (whole recording)', () => {
  const { width, height } = D_HEAT.grid
  const g = timeGrid(D_HEAT, mask(width, height))
  const apiCells = D_HEAT.cells.flat()

  it('is the API grid: 32 × 18 = 576 cells, nothing missing', () => {
    expect(D_HEAT.run_id).toBe('s4c_main_D_botsort_R')
    expect([width, height]).toEqual([32, 18])
    expect(g.cells).toHaveLength(576)
    expect(g.counts.missing).toBe(0)
  })

  it('the unmasked grid total equals the API total; drawn + hidden = total', () => {
    expect(g.total).toBe(D_HEAT.total_person_seconds)
    expect(g.total).toBe(3329.9)
    expect(Math.round((g.drawnTotal + g.hiddenTotal) * 10) / 10).toBe(g.total)
  })

  it('the counter mask hides only the staff side: 5 cells with 41.0 person-seconds', () => {
    const hiddenWithTime = g.cells.filter((c) => c.state === 'hidden' && c.value! > 0)
    expect(hiddenWithTime).toHaveLength(5)
    expect(g.hiddenTotal).toBe(41)
    expect(g.drawnTotal).toBe(3288.9)
    for (const c of g.cells.filter((x) => x.state === 'hidden')) {
      expect((c.col + 0.5) / width).toBeLessThan(G421_LAYOUT.counter.x1)
      expect((c.row + 0.5) / height).toBeGreaterThanOrEqual(G421_LAYOUT.counter.y0)
    }
  })

  it('colours every positive visible cell, leaves every zero white, and peaks at the busiest cell', () => {
    const positiveVisible = g.cells.filter((c) => c.state !== 'hidden' && c.value! > 0)
    expect(g.counts.heat).toBe(positiveVisible.length)
    expect(g.counts.heat + g.counts.zero + g.counts.hidden).toBe(576)
    expect(apiCells.filter((v) => v > 0)).toHaveLength(g.counts.heat + 5)
    expect(g.cells.filter((c) => c.state === 'heat').every((c) => c.level >= POSITIVE_FLOOR)).toBe(true)
    expect(g.cells.filter((c) => c.state === 'zero').every((c) => c.level === 0)).toBe(true)
    expect(g.max).toBe(D_HEAT.max_cell_person_seconds) // the busiest cell is on the customer side
    const top = g.cells.find((c) => c.value === g.max)!
    expect(top.level).toBe(1)
  })
})
