/**
 * Stage 8D / 8D.1 LIVE suite: the café map opens on Time spent, drawn as the API's own grid
 * (one sharp cell per API cell over the whole observed frame, white = none, one scale shared with
 * the legend), with the approximate layout as thin outlines above it. Real Vite -> FastAPI ->
 * PostgreSQL with the REAL Stage 4C pipeline D export (s4c_main_D_botsort_R) and the combined
 * G421 calibration run (ve3_g421_cal_final_full + its contract 1.1 table events). Only the
 * "zero versus missing" test intercepts a response, and says so.
 *
 *   LIVE_8D_URL           UI of the stack under test (default :5204, the 8D.1 private stack)
 *   LIVE_8D_NOMEDIA_URL   optional second UI on the same API without local recordings (video
 *                         fallback test; skipped when unset)
 */
import { expect, test, type APIRequestContext, type Page } from '@playwright/test'

const D = 's4c_main_D_botsort_R'
const COMBINED = 've3_g421_cal_final_full'
const SHOTS = process.env.LIVE_SHOTS ?? 'screenshots/cafe8d/live'

type Json = Record<string, any> // eslint-disable-line @typescript-eslint/no-explicit-any

async function api(request: APIRequestContext, route: string): Promise<Json> {
  const res = await request.get(route)
  expect(res.status(), `${route} -> HTTP ${res.status()}`).toBe(200)
  return (await res.json()) as Json
}
const heatAt = (request: APIRequestContext, run: string, asOf?: number) =>
  api(request, `/api/v1/runs/${run}/analytics/heatmap?camera_id=G421&from_ms=0&grid_w=32&grid_h=18${asOf === undefined ? '' : `&as_of_ms=${asOf}`}`)
const counterAt = async (request: APIRequestContext, run: string, asOf?: number) =>
  ((await api(request, `/api/v1/runs/${run}/analytics/visitors?camera_id=G421${asOf === undefined ? '' : `&as_of_ms=${asOf}`}`)).cameras[0] as Json)
    .cashier_visit_events as number

/** Cells with time outside the staff-side mask (cell centre x < 0.18 and y >= 0.6 is hidden). */
function visibleCells(h: Json): { visible: number; hidden: number } {
  let visible = 0
  let hidden = 0
  ;(h.cells as number[][]).forEach((row, r) =>
    row.forEach((v, c) => {
      if (v <= 0) return
      if ((c + 0.5) / h.grid.width < 0.18 && (r + 0.5) / h.grid.height >= 0.6) hidden += 1
      else visible += 1
    }),
  )
  return { visible, hidden }
}

/** The Time spent layer equals the API grid at the same instant, drawn sharp, without smoothing. */
async function expectCellsMatchApi(page: Page, h: Json) {
  const cells = page.getByTestId('heat-cells')
  await expect(cells).toHaveAttribute('data-total', String(h.total_person_seconds), { timeout: 15_000 })
  await expect(cells).toHaveAttribute('data-cells-total', String(h.total_person_seconds)) // unmasked grid total = API
  await expect(cells).toHaveAttribute('data-grid', `${h.grid.width}x${h.grid.height}`)
  const { visible, hidden } = visibleCells(h)
  await expect(cells).toHaveAttribute('data-heat-cells', String(visible))
  await expect(cells).toHaveAttribute('data-masked', String(hidden))
  await expect(cells).toHaveAttribute('data-missing-cells', '0')
  await expect(cells.locator('rect[data-v]')).toHaveCount(visible)
  const drawn = Number(await cells.getAttribute('data-drawn-total'))
  const masked = Number(await cells.getAttribute('data-masked-total'))
  expect(Math.round((drawn + masked) * 10) / 10).toBe(h.total_person_seconds)
  // Sharp: no canvas field, no blur or glow filter, no rounded cells, crisp edges.
  const map = page.getByTestId('cafe-map')
  await expect(map.locator('canvas')).toHaveCount(0)
  await expect(map.locator('filter')).toHaveCount(0)
  await expect(map.locator('[filter]')).toHaveCount(0)
  await expect(cells.locator('rect[data-v][rx]')).toHaveCount(0)
  await expect(cells).toHaveAttribute('shape-rendering', 'crispEdges')
  await expect(page.getByTestId('heat-zero')).toHaveAttribute('fill', '#ffffff')
}

/**
 * 8D.1 composition: four thin, unfilled rectangular outlines (no rounded plates), the staff side as
 * a neutral block, small labels, and heat in the open aisles between the outlined areas.
 */
async function expectComposition(page: Page, h: Json | null) {
  const map = page.getByTestId('cafe-map')
  const outlines = map.locator('rect[data-outline]')
  await expect(outlines).toHaveCount(4)
  const attrs = await outlines.evaluateAll((rs) =>
    rs.map((r) => ({
      area: r.getAttribute('data-area'),
      fill: r.getAttribute('fill'),
      rx: r.getAttribute('rx'),
      width: Number(r.getAttribute('stroke-width')),
      effect: r.getAttribute('vector-effect'),
      box: ['x', 'y', 'width', 'height'].map((k) => Number(r.getAttribute(k))),
    })),
  )
  expect(attrs.map((a) => a.area).sort()).toEqual(['coffee', 'counter', 'lounge', 'seating'])
  for (const a of attrs) {
    expect(a.fill, a.area!).toBe('none')
    expect(a.rx, a.area!).toBeNull()
    expect(a.width, a.area!).toBeLessThanOrEqual(2.5)
    expect(a.effect, a.area!).toBe('non-scaling-stroke')
  }
  await expect(map.locator('filter')).toHaveCount(0)
  await expect(map.locator('[filter]')).toHaveCount(0)
  await expect(page.getByTestId('map-counter').locator('rect').first()).toHaveAttribute('fill', '#dfe5e2')
  // Small labels: no oversized numbers or plates.
  for (const id of ['map-label-counter', 'map-label-tables', 'map-label-lounge', 'map-label-coffee', 'map-label-entrance']) {
    const size = await page.getByTestId(id).evaluate((el) => parseFloat(getComputedStyle(el).fontSize))
    expect(size, id).toBeLessThanOrEqual(12)
  }
  expect(await page.getByTestId('map-counter-visits').evaluate((el) => parseFloat(getComputedStyle(el).fontSize))).toBeLessThanOrEqual(12)
  if (!h) return
  // Heat in the aisles: API cells with time whose centre is outside every outline and the counter.
  const inside = (cx: number, cy: number) =>
    attrs.some(({ box: [x, y, w, hh] }) => cx >= x! && cx <= x! + w! && cy >= y! && cy <= y! + hh!) || (cx < 0.18 * 1920 && cy >= 0.6 * 1072)
  let aisle = 0
  ;(h.cells as number[][]).forEach((row, r) =>
    row.forEach((v, c) => {
      if (v > 0 && !inside(((c + 0.5) / h.grid.width) * 1920, ((r + 0.5) / h.grid.height) * 1072)) aisle += 1
    }),
  )
  expect(aisle).toBeGreaterThan(0)
  const drawnAisle = await page
    .getByTestId('heat-cells')
    .locator('rect[data-v]')
    .evaluateAll(
      (rs, boxes) =>
        rs.filter((r) => {
          const cx = Number(r.getAttribute('x')) + Number(r.getAttribute('width')) / 2
          const cy = Number(r.getAttribute('y')) + Number(r.getAttribute('height')) / 2
          return !boxes.some(([x, y, w, hh]) => cx >= x! && cx <= x! + w! && cy >= y! && cy <= y! + hh!) && !(cx < 0.18 * 1920 && cy >= 0.6 * 1072)
        }).length,
      attrs.map((a) => a.box),
    )
  expect(drawnAisle).toBe(aisle)
}

let errors: string[] = []
test.beforeEach(({ page }) => {
  errors = []
  page.on('pageerror', (e) => errors.push(String(e)))
})
test.afterEach(() => expect(errors).toEqual([]))

test.describe.configure({ mode: 'serial' })

test('Manager opens on Time spent: the API grid as sharp cells, legend and notes', async ({ page, request }) => {
  await page.goto(`/?source=api&run=${D}&camera=G421#/manager`)
  const map = page.getByTestId('cafe-map')
  await expect(map).toHaveAttribute('data-layer', 'time', { timeout: 15_000 })
  expect(new URL(page.url()).searchParams.get('layer')).toBeNull()
  await expect(page.getByRole('heading', { name: 'Where people spent time' })).toBeVisible()
  await expect(page.getByRole('radio', { name: 'Time spent' })).toHaveAttribute('aria-checked', 'true')
  await expect(page.getByRole('radio', { name: 'Visits by area' })).toBeVisible()
  await expect(page.getByRole('radio', { name: 'Camera' })).toBeVisible()
  const h = await heatAt(request, D)
  expect(h.grid).toMatchObject({ width: 32, height: 18 })
  await expectCellsMatchApi(page, h)
  // The busiest cell is the deep-red end of the scale; the faintest cell with time is not white.
  const cells = page.getByTestId('heat-cells')
  await expect(cells.locator(`rect[data-v="${h.max_cell_person_seconds}"]`).first()).toHaveAttribute('fill', 'rgb(122,4,26)')
  const fills = await cells.locator('rect[data-v]').evaluateAll((rs) => rs.map((r) => [Number(r.getAttribute('data-v')), r.getAttribute('fill')] as const))
  expect(fills.every(([, f]) => f !== 'rgb(255,255,255)')).toBe(true)
  // Monotonic: a cell with more time is never drawn with a lighter colour.
  const lum = (f: string | null) => f!.match(/\d+/g)!.map(Number).reduce((a, v, i) => a + v * [0.2126, 0.7152, 0.0722][i]!, 0)
  const sorted = [...fills].sort((a, b) => a[0] - b[0])
  for (let i = 1; i < sorted.length; i += 1) expect(lum(sorted[i]![1])).toBeLessThanOrEqual(lum(sorted[i - 1]![1]) + 1e-9)
  // Legend and quiet notes.
  const legend = page.getByTestId('heat-legend')
  await expect(legend).toContainText('Less time')
  await expect(legend).toContainText('More time')
  await expect(page.getByTestId('partial-coverage-label')).toHaveText('Partly out of view')
  await expect(page.getByTestId('partial-coverage-legend')).toHaveText('Partly out of view')
  await expect(page.getByTestId('heat-missing-legend')).toHaveCount(0)
  await expect(page.getByTestId('map-note')).toContainText('White means no time was recorded there.')
  await expect(page.getByTestId('map-note')).toContainText('some visits there have no reliable position and are not drawn')
  await expectComposition(page, h)
  await expect(page.getByTestId('partial-coverage')).toHaveAttribute('stroke-dasharray', /\d/)
  await expect(page.getByTestId('map-staff-side')).toHaveText('Staff side')
  // Visits stay a separate metric: the counter shows visits, the areas show time.
  await expect(page.getByTestId('map-counter-visits')).toHaveText(String(await counterAt(request, D)))
  await expect(page.getByTestId('map-counter-visits')).toHaveText('11')
  await expect(page.getByTestId('map-label-counter')).toContainText('visits')
  await expect(page.getByTestId('map-label-tables')).toContainText(/\d+m \d+s/)
  // Raw units stay in Details.
  const main = await page.locator('main').innerText()
  expect(main).not.toContain('person-seconds')
  await page.getByTestId('details-button').click()
  const note = page.getByTestId('details-panel').getByTestId('details-note-heatmap')
  await expect(note).toContainText('One square per API cell, no smoothing')
  await expect(note).toContainText('41 person-seconds inside or behind the service counter')
  await page.keyboard.press('Escape')
  await page.screenshot({ path: `${SHOTS}/01_manager_D_time_default_1366.png`, fullPage: true })
})

test('counter visits and the grid follow the playhead: 3 at 01:00, 7 at 02:50, 10 at 04:35, 11 overall', async ({ page, request }) => {
  for (const [t, expected] of [
    [60000, 3],
    [170000, 7],
    [275000, 10],
  ] as const) {
    expect(await counterAt(request, D, t)).toBe(expected)
    for (const view of ['manager', 'replay'] as const) {
      await page.goto(`/?source=api&run=${D}&camera=G421&t=${t}&autoplay=0&n=${view}${t}#/${view}`)
      await expect(page.getByTestId('sync-status')).toHaveAttribute('data-as-of', String(t), { timeout: 15_000 })
      // 01:00, 02:50 and 04:35 are all outside the box clip (02:52–03:50), so Replay shows the map.
      await expect(page.getByTestId('cafe-map')).toHaveAttribute('data-layer', 'time')
      await expect(page.getByTestId('map-counter-visits')).toHaveText(String(expected), { timeout: 10_000 })
      await expectCellsMatchApi(page, await heatAt(request, D, t))
    }
  }
  await page.goto(`/?source=api&run=${D}&camera=G421&n=all#/manager`)
  await expect(page.getByTestId('map-counter-visits')).toHaveText('11', { timeout: 15_000 })
  await expect(page.getByTestId('kpi-counter')).toHaveAttribute('data-value', '11')
})

test('views: explicit Visits by area and legacy links survive a reload; switching keeps the playhead', async ({ page }) => {
  await page.goto(`/?source=api&run=${D}&camera=G421&t=100000&autoplay=0#/replay`)
  const slider = page.getByRole('slider', { name: 'Replay position' })
  await expect(slider).toHaveAttribute('aria-valuenow', '100000', { timeout: 15_000 })
  const map = page.getByTestId('cafe-map')
  await expect(map).toHaveAttribute('data-layer', 'time')
  const before = new URL(page.url())
  await page.getByRole('radio', { name: 'Visits by area' }).click()
  await expect(map).toHaveAttribute('data-layer', 'traffic')
  await expect(page.getByTestId('traffic-areas')).toBeVisible()
  await expect(page.getByTestId('heat-cells')).toHaveCount(0)
  await expect(slider).toHaveAttribute('aria-valuenow', '100000')
  const after = new URL(page.url())
  expect(after.searchParams.get('layer')).toBe('traffic')
  expect(after.hash).toBe(before.hash)
  for (const [k, v] of before.searchParams) expect(after.searchParams.get(k), k).toBe(v)
  // Explicit traffic survives a reload, in Replay and in Manager.
  await page.reload()
  await expect(page.getByTestId('cafe-map')).toHaveAttribute('data-layer', 'traffic', { timeout: 15_000 })
  await page.evaluate(() => (window.location.hash = '#/manager'))
  await expect(page.getByTestId('cafe-map')).toHaveAttribute('data-layer', 'traffic', { timeout: 15_000 })
  await page.reload()
  await expect(page.getByTestId('cafe-map')).toHaveAttribute('data-layer', 'traffic', { timeout: 15_000 })
  // Back to the default: the parameter disappears and a reload stays on Time spent.
  await page.getByRole('radio', { name: 'Time spent' }).click()
  expect(new URL(page.url()).searchParams.get('layer')).toBeNull()
  await page.reload()
  await expect(page.getByTestId('cafe-map')).toHaveAttribute('data-layer', 'time', { timeout: 15_000 })
  // Legacy 6D / Stage 7 links.
  for (const [value, layer] of [
    ['layout', 'traffic'],
    ['heatmap', 'time'],
    ['time', 'time'],
    ['traffic', 'traffic'],
  ] as const) {
    await page.goto(`/?source=api&run=${D}&camera=G421&layer=${value}&n=${value}#/manager`)
    await expect(page.getByTestId('cafe-map')).toHaveAttribute('data-layer', layer, { timeout: 15_000 })
    await page.reload()
    await expect(page.getByTestId('cafe-map')).toHaveAttribute('data-layer', layer, { timeout: 15_000 })
    expect(new URL(page.url()).searchParams.get('layer')).toBe(value)
  }
})

test('Replay: keyboard seek keeps the view; Camera opens the box clip at the 172 s offset; Detach returns to the map', async ({ page }) => {
  await page.goto(`/?source=api&run=${D}&camera=G421&t=100000&autoplay=0#/replay`)
  const slider = page.getByRole('slider', { name: 'Replay position' })
  await expect(slider).toHaveAttribute('aria-valuenow', '100000', { timeout: 15_000 })
  await page.getByRole('heading', { name: 'Café replay' }).click() // focus outside the controls
  await page.keyboard.press('ArrowRight')
  await expect(slider).toHaveAttribute('aria-valuenow', '105000')
  await page.keyboard.press('ArrowLeft')
  await page.keyboard.press('ArrowLeft')
  await expect(slider).toHaveAttribute('aria-valuenow', '95000')
  await expect(page.getByTestId('cafe-map')).toHaveAttribute('data-layer', 'time')
  await expect(page.getByTestId('sync-status')).toHaveAttribute('data-as-of', '95000', { timeout: 10_000 })
  await expect(page.getByTestId('heatmap-scope')).toContainText('00:00–01:35', { timeout: 10_000 })
  // Inside the clip window the box clip opens by default, offset applied once.
  await page.goto(`/?source=api&run=${D}&camera=G421&t=182000&autoplay=0&n=clip#/replay`)
  const footage = page.getByTestId('footage')
  await expect(footage).toHaveAttribute('data-check', 'ok', { timeout: 20_000 })
  await expect(footage).toHaveAttribute('data-offset', '172000')
  await expect.poll(() => page.locator('video').evaluate((v: HTMLVideoElement) => Math.round(v.currentTime * 10) / 10), { timeout: 15_000 }).toBe(10)
  await page.getByRole('button', { name: 'Detach' }).click()
  await expect(page.getByTestId('cafe-map')).toHaveAttribute('data-layer', 'time')
  await expect(page.getByTestId('heat-cells')).toBeVisible()
  // Camera from the map reopens the synchronized clip at the same playhead.
  await page.getByRole('radio', { name: 'Camera' }).click()
  await expect(page.getByTestId('footage')).toHaveAttribute('data-offset', '172000', { timeout: 20_000 })
  await expect(slider).toHaveAttribute('aria-valuenow', '182000')
  await page.getByRole('button', { name: 'Detach' }).click()
  await expect(page.getByTestId('cafe-map')).toHaveAttribute('data-layer', 'time') // Camera hands back to the default view
  expect(new URL(page.url()).searchParams.get('layer')).toBeNull()
  // Manager's camera view: the paused frame at the same offset.
  await page.goto(`/?source=api&run=${D}&camera=G421&t=182000&layer=camera&n=mcam#/manager`)
  const cam = page.getByTestId('map-camera')
  await expect(cam).toHaveAttribute('data-offset', '172000', { timeout: 15_000 })
  await expect.poll(() => cam.evaluate((v: HTMLVideoElement) => Math.round(v.currentTime * 10) / 10), { timeout: 15_000 }).toBe(10)
})

test('map labels and cards filter the activity without changing the view', async ({ page }) => {
  await page.goto(`/?source=api&run=${D}&camera=G421#/manager`)
  await expect(page.getByTestId('map-counter-visits')).toHaveText('11', { timeout: 15_000 })
  const items = page.getByTestId('activity-list').locator('li')
  await page.getByTestId('map-label-counter').click()
  await expect(page.getByTestId('kpi-counter')).toHaveAttribute('aria-pressed', 'true')
  await expect(page.getByTestId('map-counter')).toHaveAttribute('data-focus', 'true')
  await expect(items.first()).toContainText('Counter visit')
  await expect(page.getByTestId('cafe-map')).toHaveAttribute('data-layer', 'time')
  await expect(page.getByTestId('heat-cells')).toBeVisible()
  await page.getByTestId('map-label-entrance').click()
  await expect(page.getByTestId('kpi-entries')).toHaveAttribute('aria-pressed', 'true')
  await expect(items).toHaveCount(2)
  await page.getByRole('button', { name: 'Clear filter' }).click()
  await expect(items).toHaveCount(5)
  await expect(page.getByTestId('cafe-map')).toHaveAttribute('data-layer', 'time')
})

test('combined run (table + visitor events on one recording): the door map opens on Time spent and matches the API', async ({ page, request }) => {
  await page.goto(`/?source=api&run=${COMBINED}&camera=G421#/manager`)
  const section = page.getByTestId('combined-door-summary')
  await expect(section).toBeVisible({ timeout: 15_000 })
  const map = section.getByTestId('cafe-map')
  await expect(map).toHaveAttribute('data-layer', 'time')
  await expectCellsMatchApi(page, await heatAt(request, COMBINED))
  await expect(section.getByTestId('map-counter-visits')).toHaveText(String(await counterAt(request, COMBINED)))
  await page.getByRole('radio', { name: 'Visits by area' }).click()
  await expect(map).toHaveAttribute('data-layer', 'traffic')
  await page.reload()
  await expect(page.getByTestId('combined-door-summary').getByTestId('cafe-map')).toHaveAttribute('data-layer', 'traffic', { timeout: 15_000 })
  await page.getByRole('radio', { name: 'Time spent' }).click()
  // The combined Replay keeps its table layout (no café map there); it must still load cleanly.
  await page.goto(`/?source=api&run=${COMBINED}&camera=G421&t=60000&autoplay=0#/replay`)
  await expect(page.getByTestId('sync-status')).toHaveAttribute('data-as-of', '60000', { timeout: 15_000 })
  await page.goto(`/?source=api&run=${COMBINED}&camera=G421#/manager`)
  await expect(page.getByTestId('combined-door-summary').getByTestId('cafe-map')).toHaveAttribute('data-layer', 'time', { timeout: 15_000 })
  await page.screenshot({ path: `${SHOTS}/05_combined_manager_time_1366.png`, fullPage: true })
})

test('Visits by area: thin outlines and counts only, no glow, no fills, plus a ranked list', async ({ page, request }) => {
  await page.goto(`/?source=api&run=${D}&camera=G421&layer=traffic#/manager`)
  const map = page.getByTestId('cafe-map')
  await expect(map).toHaveAttribute('data-layer', 'traffic', { timeout: 15_000 })
  await expect(page.getByTestId('heat-cells')).toHaveCount(0)
  await expect(page.getByTestId('heat-legend')).toHaveCount(0)
  await expect(page.getByTestId('traffic-legend')).toHaveText('Labels: recorded visits per area, not positions')
  await expectComposition(page, null)
  const j = await api(request, `/api/v1/runs/${D}/analytics/journeys?camera_id=G421`)
  const counter = await counterAt(request, D)
  for (const z of j.zones as Json[]) {
    if (z.zone_id === 'queue') {
      await expect(page.locator('[data-zone="queue"]')).toHaveCount(0)
      continue
    }
    const expected = z.zone_id === 'counter' ? counter : z.qualified_stays
    await expect(page.getByTestId('traffic-areas').locator(`[data-zone="${z.zone_id}"]`)).toHaveAttribute('data-visits', String(expected))
    await expect(page.getByTestId(`zone-row-${z.zone_id}`)).toHaveAttribute('data-visits', String(expected))
  }
  await expect(page.getByTestId('map-label-tables')).toContainText('59')
  await expect(page.getByTestId('map-counter-visits')).toHaveText('11')
  // Nothing inside an area is filled: the outlines are the only drawing apart from the counter block.
  const filled = await map.locator('svg[role="img"] rect').evaluateAll((rs) => rs.filter((r) => !['none', null].includes(r.getAttribute('fill'))).map((r) => r.getAttribute('fill')))
  expect(filled).toEqual(['#dfe5e2'])
  await page.screenshot({ path: `${SHOTS}/07_visits_by_area_1366.png`, fullPage: true })
})

test('backward seek in Replay: the counter and the grid follow the playhead back from 04:35 to 02:50', async ({ page, request }) => {
  await page.goto(`/?source=api&run=${D}&camera=G421&t=275000&autoplay=0#/replay`)
  const slider = page.getByRole('slider', { name: 'Replay position' })
  await expect(slider).toHaveAttribute('aria-valuenow', '275000', { timeout: 15_000 })
  await expect(page.getByTestId('map-counter-visits')).toHaveText('10', { timeout: 10_000 })
  await page.getByRole('heading', { name: 'Café replay' }).click()
  for (let i = 0; i < 21; i += 1) await page.keyboard.press('ArrowLeft')
  await expect(slider).toHaveAttribute('aria-valuenow', '170000')
  await expect(page.getByTestId('sync-status')).toHaveAttribute('data-as-of', '170000', { timeout: 10_000 })
  await expect(page.getByTestId('cafe-map')).toHaveAttribute('data-layer', 'time')
  await expect(page.getByTestId('map-counter-visits')).toHaveText('7', { timeout: 10_000 })
  await expectCellsMatchApi(page, await heatAt(request, D, 170000))
})

test('zero versus missing (INTERCEPTED: the real D heatmap with row 0 cut to 30 cells)', async ({ page, request }) => {
  const real = await heatAt(request, D)
  expect((real.cells as number[][])[0]!.slice(30)).toEqual([0, 0]) // the two removed cells are real zeros
  await page.route('**/analytics/heatmap?**', async (route) => {
    const res = await route.fetch()
    const body = (await res.json()) as Json
    body.cells[0] = body.cells[0].slice(0, 30)
    await route.fulfill({ response: res, json: body })
  })
  await page.goto(`/?source=api&run=${D}&camera=G421&n=missing#/manager`)
  const cells = page.getByTestId('heat-cells')
  await expect(cells).toHaveAttribute('data-missing-cells', '2', { timeout: 15_000 })
  await expect(cells.locator('rect[data-missing]')).toHaveCount(2)
  await expect(cells.locator('rect[data-missing]').first()).toHaveAttribute('fill', 'url(#rym-missing)')
  await expect(page.getByTestId('heat-missing-legend')).toHaveText('No data')
  const zeros = (real.cells as number[][]).flat().filter((v) => v === 0).length
  const hiddenZeros = (real.cells as number[][]).flatMap((row, r) => row.filter((v, c) => v === 0 && (c + 0.5) / 32 < 0.18 && (r + 0.5) / 18 >= 0.6)).length
  await expect(cells).toHaveAttribute('data-zero-cells', String(zeros - hiddenZeros - 2))
  await expect(cells).toHaveAttribute('data-cells-total', String(real.total_person_seconds)) // no value was lost or invented
  await page.unroute('**/analytics/heatmap?**')
})

test('phone 390 × 844: views, cells, legend and counter fit without horizontal scrolling', async ({ browser, request }) => {
  const ctx = await browser.newContext({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true })
  const page = await ctx.newPage()
  page.on('pageerror', (e) => errors.push(String(e)))
  for (const view of ['manager', 'replay'] as const) {
    await page.goto(`/?source=api&run=${D}&camera=G421&t=275000&autoplay=0&n=p${view}#/${view}`)
    await expect(page.getByTestId('cafe-map')).toHaveAttribute('data-layer', 'time', { timeout: 15_000 })
    await expectCellsMatchApi(page, await heatAt(request, D, 275000))
    await expect(page.getByTestId('map-counter-visits')).toHaveText('10')
    const frame = (await page.getByTestId('map-frame').boundingBox())!
    for (const name of ['Time spent', 'Visits by area', 'Camera']) {
      const b = (await page.getByRole('radio', { name }).boundingBox())!
      expect(b.x, name).toBeGreaterThanOrEqual(0)
      expect(b.x + b.width, name).toBeLessThanOrEqual(390)
    }
    for (const id of ['map-label-counter', 'map-label-entrance']) {
      const b = (await page.getByTestId(id).boundingBox())!
      expect(b.x).toBeGreaterThanOrEqual(frame.x - 1)
      expect(b.x + b.width).toBeLessThanOrEqual(frame.x + frame.width + 1)
    }
    await expect(page.getByTestId('heat-legend')).toBeVisible()
    await expect(page.getByTestId('partial-coverage-legend')).toBeVisible()
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
    await page.screenshot({ path: `${SHOTS}/06_phone_${view}_275s.png`, fullPage: true })
  }
  await ctx.close()
})

test('video fallback: without the local recording the map still opens on Time spent and Camera says so', async ({ browser, request }) => {
  const base = process.env.LIVE_8D_NOMEDIA_URL
  test.skip(!base, 'LIVE_8D_NOMEDIA_URL (a UI without local recordings) is not set')
  const page = await browser.newPage({ baseURL: base, viewport: { width: 1366, height: 768 } })
  page.on('pageerror', (e) => errors.push(String(e)))
  await page.goto(`/?source=api&run=${D}&camera=G421&t=182000&autoplay=0#/replay`)
  await expect(page.getByTestId('sync-status')).toHaveAttribute('data-as-of', '182000', { timeout: 15_000 })
  // Inside the clip window, but the recording is absent: the map stays, nothing pretends to play.
  await expect(page.getByTestId('footage')).toHaveCount(0)
  await expect(page.getByTestId('cafe-map')).toHaveAttribute('data-layer', 'time')
  await expectCellsMatchApi(page, await heatAt(request, D, 182000))
  await page.getByRole('radio', { name: 'Camera' }).click()
  await expect(page.getByTestId('camera-unavailable')).toContainText('The café recording is not on this machine.')
  await page.reload()
  await expect(page.getByTestId('camera-unavailable')).toContainText('not on this machine', { timeout: 15_000 })
  await page.getByRole('radio', { name: 'Time spent' }).click()
  await expect(page.getByTestId('heat-cells')).toBeVisible()
  await page.goto(`/?source=api&run=${D}&camera=G421&n=nm#/manager`)
  await expect(page.getByTestId('cafe-map')).toHaveAttribute('data-layer', 'time', { timeout: 15_000 })
  // No recording on this machine: no Watch buttons are offered at all.
  await expect(page.getByTestId('activity-list').locator('li').first()).toContainText('Counter visit')
  await expect(page.getByRole('button', { name: /^Watch/ })).toHaveCount(0)
  await page.close()
})
