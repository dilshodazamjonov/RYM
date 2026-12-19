import { readFileSync } from 'node:fs'
import path from 'node:path'
import { describe, expect, it } from 'vitest'
import { counterMaskSummary, G421_LAYOUT, layoutFor, maskedByCounter } from '@/data/layouts/g421'
import { catalogEntry, RUN_CATALOG } from '@/data/api/catalog'

const CONFIG = path.resolve(import.meta.dirname, '../../../config/cameras')
type Zone = { zone_id?: string; id?: string; polygon?: number[][]; points?: number[][] }
type Gate = { gate_id?: string; id?: string; threshold: number[][]; interior: number[][] }
type Config = { frame_width?: number; frame_height?: number; frame_size_px?: number[]; zones: Zone[]; gates: Gate[]; uncertain_areas?: Zone[] }
const read = (p: string) => JSON.parse(readFileSync(path.join(CONFIG, p), 'utf8')) as Config
const zone = (c: Config, id: string) => [...c.zones, ...(c.uncertain_areas ?? [])].find((z) => (z.zone_id ?? z.id) === id)
const pts = (z: Zone | undefined) => z?.polygon ?? z?.points

describe('G421 café layout matches the layout configs', () => {
  for (const file of ['visitor_events/experimental/G421.R_recommended.json', 'visitor_events/G421.json', 'drafts/G421_geometry.json']) {
    it(`uses the gate, service area and blocked view of ${file}`, () => {
      const c = read(file)
      expect(c.frame_size_px ?? [c.frame_width, c.frame_height]).toEqual([1920, 1072])
      const gate = c.gates.find((g) => (g.gate_id ?? g.id) === 'glass_right')!
      expect(G421_LAYOUT.entrance.threshold).toEqual(gate.threshold)
      expect(G421_LAYOUT.entrance.interior).toEqual(gate.interior)
      expect(G421_LAYOUT.serviceArea).toEqual(pts(zone(c, 'counter')))
      expect(G421_LAYOUT.blocked).toEqual(pts(zone(c, 'sign')))
      expect(G421_LAYOUT.configs).toContain(path.basename(file))
    })
  }

  it('keeps every drawn shape inside the normalised frame', () => {
    const rects = [G421_LAYOUT.counter, ...G421_LAYOUT.areas.map((a) => a.rect)]
    for (const r of rects) {
      expect(0 <= r.x0 && r.x0 < r.x1 && r.x1 <= 1 && 0 <= r.y0 && r.y0 < r.y1 && r.y1 <= 1).toBe(true)
    }
    for (const [x, y] of [...G421_LAYOUT.areas.map((a) => a.callout), G421_LAYOUT.entranceCallout]) {
      expect(x >= 0 && x <= 1 && y >= 0 && y <= 1).toBe(true)
    }
  })

  it('attaches the service counter to the bottom-left edges, with customers on its right', () => {
    const c = G421_LAYOUT.counter
    expect([c.x0, c.y1]).toEqual([0, 1])
    // Its right edge is the left edge of the customer service area, which it never covers.
    const areaLeft = Math.min(...G421_LAYOUT.serviceArea.map(([x]) => x))
    expect(Math.abs(c.x1 - areaLeft)).toBeLessThan(0.005)
    for (const [x] of G421_LAYOUT.serviceArea) expect(x).toBeGreaterThanOrEqual(c.x1)
  })
})

describe('counter mask (drawing only)', () => {
  it('hides cells whose centre is inside the counter and nothing on the customer side', () => {
    // 32×18 grid: column 5 is centred at x = 0.172 (inside), column 6 at 0.203 (customer side);
    // row 10 is centred at y = 0.583 (above the counter), row 11 at 0.639 (inside).
    expect(maskedByCounter(G421_LAYOUT, 5, 11, 32, 18)).toBe(true)
    expect(maskedByCounter(G421_LAYOUT, 0, 17, 32, 18)).toBe(true)
    expect(maskedByCounter(G421_LAYOUT, 6, 17, 32, 18)).toBe(false)
    expect(maskedByCounter(G421_LAYOUT, 5, 10, 32, 18)).toBe(false)
  })

  it('reports what it hides and never changes the data', () => {
    const cells = Array.from({ length: 18 }, () => Array.from({ length: 32 }, () => 0))
    cells[17]![2] = 31.2 // behind the counter
    cells[11]![4] = 2.5 // inside the counter
    cells[17]![7] = 137.4 // customer side, kept
    const before = JSON.stringify(cells)
    expect(counterMaskSummary(G421_LAYOUT, cells)).toEqual({ cells: 2, personSeconds: 33.7 })
    expect(JSON.stringify(cells)).toBe(before)
  })
})

describe('layout selection', () => {
  it('is used only for G421 runs that declare it, with a matching config', () => {
    const d = catalogEntry('s4c_main_D_botsort_R')!
    expect(layoutFor(d.layout, 'G421', 'config/cameras/visitor_events/experimental/G421.R_recommended.json')).toBe(G421_LAYOUT)
    expect(layoutFor(d.layout, 'G421', null)).toBe(G421_LAYOUT)
    expect(layoutFor(d.layout, 'G421', 'config/cameras/visitor_events/G421.other.json')).toBeNull()
    expect(layoutFor(d.layout, 'G420', null)).toBeNull()
    expect(layoutFor(catalogEntry('syn_cafe_sample')?.layout, 'S901', null)).toBeNull()
    expect(layoutFor(catalogEntry('demo1')?.layout, 'hall', null)).toBeNull()
    expect(RUN_CATALOG.filter((e) => e.layout).map((e) => [e.runId, e.cameraId])).toEqual([
      ['s4c_main_D_botsort_R', 'G421'],
      ['ve3_g421_cal_final_full', 'G421'],
    ])
  })
})
