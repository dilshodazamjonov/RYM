/**
 * LIVE integration: real Vite app -> Vite /api proxy -> FastAPI -> PostgreSQL.
 * No successful request is intercepted. Every UI value is compared with the
 * HTTP response of the same analytics route at the same as_of_ms.
 * Only the explicit offline/retry test blocks requests, then removes the block.
 */
import { existsSync } from 'node:fs'
import path from 'node:path'
import { expect, test, type APIRequestContext, type Page } from '@playwright/test'

const HALL_RUN = 'demo1'
const G421_RUN = 've3_g421_cal_final_full'
const EMPTY_RUN = 've3_g420_entr_final_0_60'
// Browser-compatible H.264 copy of outputs/visitor_events/ve3_g421_cal_final_full/G421/annotated.mp4
// (the original is MPEG-4 Part 2, which Chromium cannot decode). See README "Local footage".
const G421_CLIP = process.env.RYM_G421_CAL_CLIP ?? path.resolve(import.meta.dirname, '../../.demo-media/ve3_g421_cal_final_full_G421_annotated_h264.mp4')
const G421_ORIGINAL = path.resolve(import.meta.dirname, '../../../outputs/visitor_events/ve3_g421_cal_final_full/G421/annotated.mp4')

type Json = Record<string, any> // eslint-disable-line @typescript-eslint/no-explicit-any

async function api(request: APIRequestContext, route: string): Promise<Json> {
  const res = await request.get(route)
  expect(res.status(), `${route} -> HTTP ${res.status()}`).toBe(200)
  return (await res.json()) as Json
}

const analytics = (request: APIRequestContext, run: string, section: string, asOf: number, camera: string, extra = '') =>
  api(request, `/api/v1/runs/${run}/analytics/${section}?as_of_ms=${asOf}&camera_id=${camera}${extra}`)

const SHOTS = process.env.LIVE_SHOTS ?? 'screenshots/s6/live'

/** Run selection lives in the Details sheet; switch and close it again. */
async function switchRun(page: Page, runId: string) {
  await page.getByTestId('details-button').click()
  await page.getByRole('combobox', { name: 'Run' }).click()
  await page.getByRole('option', { name: new RegExp(`^${runId}`) }).click()
  await page.keyboard.press('Escape')
  await expect(page.getByTestId('details-panel')).toHaveCount(0)
}

let nonce = 0
/** Open a run paused at an exact playhead and wait for the backend snapshot at that instant. */
async function open(page: Page, run: string, t: number, view: 'replay' | 'staff' | 'manager', camera?: string) {
  nonce += 1
  const cam = camera ? `&camera=${camera}` : ''
  await page.goto(`/?source=api&run=${run}${cam}&autoplay=0&t=${t}&n=${nonce}#/${view}`)
  await expectSnapshot(page, t)
}

async function expectSnapshot(page: Page, t: number, state = /match|pending/) {
  const chip = page.getByTestId('sync-status')
  await expect(chip).toHaveAttribute('data-as-of', String(t), { timeout: 10_000 })
  await expect(chip).toHaveAttribute('data-state', state)
}

const errors = new WeakMap<Page, string[]>()
const probe404 = new WeakMap<Page, number>()
test.beforeEach(async ({ page }) => {
  const list: string[] = []
  errors.set(page, list)
  probe404.set(page, 0)
  page.on('console', (m) => m.type() === 'error' && list.push(m.text()))
  page.on('pageerror', (e) => list.push(String(e)))
  // On a flag-off API the Stage 5B.2 capability probe (GET /runs/{id}/media) answers 404 by design.
  page.on('response', (r) => r.status() === 404 && /\/api\/v1\/runs\/[^/]+\/media$/.test(new URL(r.url()).pathname) && probe404.set(page, (probe404.get(page) ?? 0) + 1))
})
test.afterEach(async ({ page }) => {
  let expected = probe404.get(page) ?? 0
  const rest = (errors.get(page) ?? []).filter((e) => !(e.includes('status of 404') && expected-- > 0))
  expect(rest).toEqual([])
})

test.beforeAll(async ({ request }) => {
  const ready = await request.get('/ready').catch(() => null)
  const runs = await request.get('/api/v1/runs?limit=200')
  expect(runs.status(), 'Backend API must be reachable through the Vite /api proxy').toBe(200)
  void ready
  const ids = ((await runs.json()) as Json).items.map((r: Json) => r.run_id)
  expect(ids, 'demo1 must be imported (see README)').toContain(HALL_RUN)
})

test.describe('demo1 / hall against the live API', () => {
  test('T04 lifecycle: dirty 31 s, opens 76 s, 14 s at 90 s, resolves once at 119 s', async ({ page, request }) => {
    // 31 000: dirty, no incident.
    await open(page, HALL_RUN, 31000, 'staff', 'hall')
    const t31 = await analytics(request, HALL_RUN, 'tables', 31000, 'hall')
    const t04at31 = t31.tables.find((t: Json) => t.table_id === 'T04')
    expect(t04at31.current_state).toBe('dirty')
    await expect(page.getByTestId('map-T04')).toHaveAttribute('data-state', 'dirty')
    await expect(page.getByTestId('task-T04')).toHaveCount(0)

    // 75 999: nothing open; 76 000: exactly one.
    await open(page, HALL_RUN, 75999, 'staff', 'hall')
    const i75 = await analytics(request, HALL_RUN, 'incidents', 75999, 'hall')
    expect(i75.performance.active_incidents).toBe(0)
    await expect(page.getByTestId('task-T04')).toHaveCount(0)

    await open(page, HALL_RUN, 76000, 'staff', 'hall')
    const i76 = await analytics(request, HALL_RUN, 'incidents', 76000, 'hall')
    expect(i76.performance.active_incidents).toBe(1)
    expect(i76.incidents[0].elapsed_since_open_ms).toBe(0)
    await expect(page.locator('[data-testid^="task-"][data-status]')).toHaveCount(1)
    await expect(page.getByTestId('task-T04')).toHaveAttribute('data-status', 'open')

    // 90 000: alert timer 14 s from elapsed_since_open_ms.
    await open(page, HALL_RUN, 90000, 'replay', 'hall')
    const i90 = await analytics(request, HALL_RUN, 'incidents', 90000, 'hall', '&status=open&status=review')
    expect(i90.incidents).toHaveLength(1)
    expect(i90.incidents[0].elapsed_since_open_ms).toBe(14000)
    const timer = page.getByTestId('task-T04').getByTestId('task-timer')
    await expect(timer).toHaveAttribute('data-source', 'api')
    await expect(timer).toHaveAttribute('data-ms', '14000')
    await expect(timer).toContainText('00:14')
    await expect(page.getByTestId('scene-status')).toContainText('Needs cleaning · 00:14 since alert')
    await page.screenshot({ path: `${SHOTS}/d1366_api_replay_T04_open_90s.png` })

    // 118 999 still open; 119 000 resolved once, both events applied.
    await open(page, HALL_RUN, 118999, 'staff', 'hall')
    await expect(page.getByTestId('task-T04')).toHaveAttribute('data-status', 'open')
    expect((await analytics(request, HALL_RUN, 'incidents', 118999, 'hall')).performance.active_incidents).toBe(1)

    await open(page, HALL_RUN, 119000, 'replay', 'hall')
    const i119 = await analytics(request, HALL_RUN, 'incidents', 119000, 'hall')
    expect(i119.performance.resolved_incidents).toBe(1)
    expect(i119.incidents[0]).toMatchObject({ status: 'resolved', alert_to_resolution_ms: 43000, dirty_to_resolution_ms: 88000 })
    await expect(page.getByTestId('task-T04')).toHaveCount(0)
    await expect(page.getByTestId('scene')).toHaveAttribute('data-state', 'clear')
    await expect(page.getByTestId('scene-status')).toContainText('Clear · confirmed by camera')
    await page.getByRole('tab', { name: /History/ }).click()
    await expect(page.getByRole('tab', { name: /History/ })).toContainText('History · 1')
    // T04 is the focus table, so its card is already expanded; expand only if needed.
    if (!(await page.getByTestId('alert-to-resolution').isVisible())) {
      await page.getByTestId('task-T04').getByRole('button', { name: /Table 04/ }).click()
    }
    await expect(page.getByTestId('alert-to-resolution')).toHaveText('43s')
    await expect(page.getByTestId('dirty-to-resolution')).toHaveText('1m 28s')
    await page.mouse.move(5, 760)
    await page.waitForTimeout(400) // let the 150 ms tab transition finish before capturing
    await page.screenshot({ path: `${SHOTS}/d1366_api_replay_T04_resolved_119s.png` })

    // Seek back from the resolved state to 90 s: one open incident, 14 s again.
    const slider = page.getByRole('slider', { name: 'Replay position' })
    await slider.focus()
    for (let i = 0; i < 29; i += 1) await page.keyboard.press('ArrowLeft')
    await expect(slider).toHaveAttribute('aria-valuenow', '90000')
    await expectSnapshot(page, 90000, /match/)
    await page.getByRole('tab', { name: /Active/ }).click()
    await expect(page.locator('[data-testid^="task-T"][data-status]')).toHaveCount(1)
    await expect(page.getByTestId('task-T04').getByTestId('task-timer')).toHaveAttribute('data-ms', '14000')
  })

  test('pause, restart, rapid seeks and view changes never duplicate tasks', async ({ page, request }) => {
    await open(page, HALL_RUN, 90000, 'replay', 'hall')
    const slider = page.getByRole('slider', { name: 'Replay position' })
    await slider.focus()
    // Rapid seeks across the open/resolved boundaries.
    for (const key of ['End', 'Home', 'End', 'PageDown', 'PageDown', 'PageDown', 'Home', 'End']) await page.keyboard.press(key)
    await expect(slider).toHaveAttribute('aria-valuenow', '119000')
    await expectSnapshot(page, 119000, /match/)
    await expect(page.locator('[data-testid^="task-T"][data-status="open"]')).toHaveCount(0)
    for (let i = 0; i < 29; i += 1) await page.keyboard.press('ArrowLeft')
    await expectSnapshot(page, 90000, /match/)

    // View changes keep the playhead and show one task.
    for (const view of ['Staff', 'Manager', 'Replay', 'Staff']) {
      await page.getByRole('link', { name: view }).click()
      await expectSnapshot(page, 90000, /match/)
    }
    await expect(page.locator('[data-testid^="task-T"][data-status]')).toHaveCount(1)
    const overview = await analytics(request, HALL_RUN, 'overview', 90000, 'hall')
    await page.getByRole('link', { name: 'Manager' }).click()
    await expect(page.getByTestId('kpi-unresolved')).toContainText(String(overview.cleaning.active_incidents))
    await expect(page.getByTestId('manager-scope')).toHaveAttribute('data-mode', 'replay')

    // Left panel switch preserves playback position.
    await page.getByRole('link', { name: 'Replay' }).click()
    await page.getByRole('radio', { name: 'Manager' }).click()
    await expect(slider).toHaveAttribute('aria-valuenow', '90000')
    await page.getByRole('radio', { name: 'Staff queue' }).click()

    // Restart: clean run at 0, matching the API at 0.
    await page.getByRole('button', { name: 'Restart replay' }).click()
    await expect(slider).toHaveAttribute('aria-valuenow', '0')
    await expectSnapshot(page, 0, /match/)
    await expect(page.locator('[data-testid^="task-T"][data-status]')).toHaveCount(0)
  })

  test('ordinary playback at 1x and 5x, reconciled every ~1.5 s, not per frame', async ({ page }) => {
    await open(page, HALL_RUN, 70000, 'replay', 'hall')
    const slider = page.getByRole('slider', { name: 'Replay position' })
    const overviewCalls: string[] = []
    page.on('request', (r) => r.url().includes('/analytics/overview') && overviewCalls.push(r.url()))

    await page.getByRole('radio', { name: '1 times speed' }).click()
    await page.getByRole('button', { name: 'Play', exact: true }).click()
    await page.waitForTimeout(2000)
    await page.getByRole('button', { name: 'Pause', exact: true }).click()
    const at1 = Number(await slider.getAttribute('aria-valuenow'))
    expect(at1).toBeGreaterThan(71200)
    expect(at1).toBeLessThan(73500)
    await expectSnapshot(page, at1, /match/)
    // 2 s of playback: one or two periodic syncs plus one on pause; never per-frame.
    expect(overviewCalls.length).toBeGreaterThanOrEqual(2)
    expect(overviewCalls.length).toBeLessThanOrEqual(4)

    overviewCalls.length = 0
    await page.getByRole('radio', { name: '5 times speed' }).click()
    await page.getByRole('button', { name: 'Play', exact: true }).click()
    await page.waitForTimeout(2000)
    await page.getByRole('button', { name: 'Pause', exact: true }).click()
    const at5 = Number(await slider.getAttribute('aria-valuenow'))
    expect(at5 - at1).toBeGreaterThan(8000)
    expect(at5 - at1).toBeLessThan(13000)
    await expectSnapshot(page, at5, /match/)
    expect(overviewCalls.length).toBeLessThanOrEqual(4)
    // Crossing 76 s at 5x opened exactly one task.
    await expect(page.locator('[data-testid^="task-T"][data-status]')).toHaveCount(1)
  })

  test('T02 unknown from 60 s to 68 s, then clear; occupancy matches the API', async ({ page, request }) => {
    for (const [t, state] of [
      [59999, 'clear'],
      [60000, 'unknown'],
      [67999, 'unknown'],
      [68000, 'clear'],
    ] as const) {
      await open(page, HALL_RUN, t, 'staff', 'hall')
      const tables = await analytics(request, HALL_RUN, 'tables', t, 'hall')
      expect(tables.tables.find((x: Json) => x.table_id === 'T02').current_state).toBe(state)
      await expect(page.getByTestId('map-T02')).toHaveAttribute('data-state', state)
    }
    // Full replay: observed occupancy per table, unknown time excluded.
    await open(page, HALL_RUN, 119000, 'manager', 'hall')
    const full = await analytics(request, HALL_RUN, 'tables', 119000, 'hall')
    const pct = Object.fromEntries(full.tables.map((x: Json) => [x.table_id, x.utilization.occupancy_pct]))
    expect(pct.T01).toBe(69.23)
    expect(pct.T04).toBe(24.79)
    expect(pct.T02).toBe(0)
    const t02 = full.tables.find((x: Json) => x.table_id === 'T02')
    expect(t02.utilization).toMatchObject({ unknown_ms: 8000, unobserved_ms: 2000, reliable_observed_ms: 109000 })
    for (const id of ['T01', 'T02', 'T04']) {
      await expect(page.getByTestId(`map-${id}`)).toHaveAttribute('data-occupancy', String(pct[id]))
    }
    await expect(page.getByTestId('map-T01')).toContainText('69.23% occupied')
    await expect(page.getByTestId('map-T04')).toContainText('24.79% occupied')
    // Stage 8B.1: camera-confirmation figures belong to camera verification, which is off by default,
    // so the Manager does not show them; the camera's own measurements stay in the API unchanged.
    await expect(page.getByTestId('kpi-alert-to-resolution')).toHaveCount(0)
    await expect(page.getByTestId('kpi-dirty-to-resolution')).toHaveCount(0)
    const incidents = await analytics(request, HALL_RUN, 'incidents', 119000, 'hall')
    expect(incidents.incidents.find((x: Json) => x.table_id === 'T04')).toMatchObject({ alert_to_resolution_ms: 43000, dirty_to_resolution_ms: 88000 })
    await page.getByTestId('details-button').click()
    // Stage 8B: the API no longer reports the two false "duration mismatch" notes; producer
    // durations keep their own meaning (docs/table_contract.md).
    await expect(page.getByTestId('diagnostics')).toHaveCount(0)
    await page.keyboard.press('Escape')
    await page.screenshot({ path: `${SHOTS}/d1366_api_manager_demo1_119s.png`, fullPage: true })
  })
})

test.describe('ve3_g421_cal_final_full / G421 against the live API', () => {
  test('visitor event totals at 60 s, 180 s and the end equal the API', async ({ page, request }) => {
    const end = (await api(request, `/api/v1/runs/${G421_RUN}/analytics/overview?camera_id=G421`)).timeline.as_of_ms
    // 5B.1-only API: latest event (265 700). With the 5B.2 media import: verified duration (300 033).
    expect([265700, 300033]).toContain(end)
    for (const t of [60000, 180000, end]) {
      await open(page, G421_RUN, t, 'manager', 'G421')
      const v = await analytics(request, G421_RUN, 'visitors', t, 'G421')
      const cam = v.cameras.find((c: Json) => c.camera_id === 'G421')
      await expect(page.getByTestId('kpi-entries')).toHaveAttribute('data-value', String(cam.entries), { timeout: 10_000 })
      await expect(page.getByTestId('kpi-counter')).toHaveAttribute('data-value', String(cam.cashier_visit_events))
      // Exits and tracker identities are technical: Details only.
      await page.getByTestId('details-button').click()
      const note = page.getByTestId('details-note-visitors')
      await expect(note).toContainText(`${cam.exits} (low confidence`)
      await expect(note).toContainText(`${cam.cashier_visit_events} events from ${cam.tracks_with_cashier_visit} tracker identities`)
      await page.keyboard.press('Escape')
      if (t === end) {
        // Baseline export totals (Stage 4B report): 2 entries, 1 exit, 12 counter interactions, 10 tracker IDs.
        expect(cam).toMatchObject({ entries: 2, exits: 1, cashier_visit_events: 12, tracks_with_cashier_visit: 10, track_lost_events: 2 })
        await expect(page.getByTestId('timeline-label')).toHaveCount(0) // Manager has no full transport
        await page.screenshot({ path: `${SHOTS}/d1366_api_manager_g421_end.png`, fullPage: true })
      }
    }
  })

  test('rapid run switching keeps data separate; footage never leaks across runs', async ({ page }) => {
    await open(page, HALL_RUN, 90000, 'replay', 'hall')
    for (const target of [G421_RUN, HALL_RUN, G421_RUN, HALL_RUN, G421_RUN]) await switchRun(page, target)
    await expect(page.getByTestId('scenario')).toContainText('Café calibration · Recorded')
    await expect(page.getByTestId('sync-status')).toHaveAttribute('data-state', /match|pending/, { timeout: 10_000 })
    await expect(page.locator('[data-testid^="task-T"]')).toHaveCount(0)
    await page.getByRole('link', { name: 'Manager' }).click()
    await expect(page.getByTestId('kpi-entries')).toBeVisible()
    await expect(page.getByTestId('kpi-unresolved')).toHaveCount(0)

    test.skip(!existsSync(G421_CLIP), 'Browser-compatible G421 clip not prepared (see README)')
    await page.getByRole('link', { name: 'Replay' }).click()
    await page.getByRole('button', { name: 'Attach footage' }).click()
    await page.getByLabel('Video file').setInputFiles(G421_CLIP)
    await page.getByRole('checkbox').check()
    await page.getByRole('dialog').getByRole('button', { name: 'Attach footage' }).click()
    await expect(page.getByTestId('footage')).toHaveAttribute('data-check', 'ok', { timeout: 15_000 })
    // The G421 clip starts at run time 0 (report: processing 0–300 000 ms), so video time = run time.
    const slider = page.getByRole('slider', { name: 'Replay position' })
    await slider.focus()
    for (let i = 0; i < 60; i += 1) await page.keyboard.press('ArrowRight')
    await expect.poll(() => page.locator('video').evaluate((v: HTMLVideoElement) => Math.round(v.currentTime))).toBe(60)
    await page.screenshot({ path: `${SHOTS}/d1366_api_replay_g421_footage.png` })

    // Switching to the hall run drops the G421 video immediately.
    await switchRun(page, HALL_RUN)
    await expect(page.locator('video')).toHaveCount(0)
    await expect(page.getByText('Illustration, not camera footage')).toBeVisible()

    // G421 footage on the hall run is refused (1920x1072 vs hall 1280x720).
    await page.getByRole('button', { name: 'Attach footage' }).click()
    await page.getByLabel('Video file').setInputFiles(G421_CLIP)
    await page.getByRole('checkbox').check()
    await page.getByRole('dialog').getByRole('button', { name: 'Attach footage' }).click()
    await expect(page.getByTestId('footage-refused')).toContainText('not this camera')
    await page.getByRole('button', { name: 'Detach' }).click()

    // The untouched original is undecodable in Chromium: refused with a clear reason, clock not taken over.
    if (existsSync(G421_ORIGINAL)) {
      await switchRun(page, G421_RUN)
      await page.getByRole('button', { name: 'Attach footage' }).click()
      await page.getByLabel('Video file').setInputFiles(G421_ORIGINAL)
      await page.getByRole('checkbox').check()
      await page.getByRole('dialog').getByRole('button', { name: 'Attach footage' }).click()
      await expect(page.getByTestId('footage-refused')).toContainText('cannot decode', { timeout: 20_000 })
    }
  })

  test('empty run shows an explicit empty state, never zeros or sample data', async ({ page, request }) => {
    const events = await api(request, `/api/v1/runs/${EMPTY_RUN}/events`)
    expect(events.items).toHaveLength(0)
    await page.goto(`/?source=api&run=${EMPTY_RUN}&autoplay=0#/manager`)
    await expect(page.getByTestId('data-empty')).toContainText('This run has no events')
    await expect(page.getByText('Illustrative data')).toHaveCount(0)
  })

  test('offline then retry recovers without switching to sample data', async ({ page }) => {
    await page.route('**/api/v1/**', (route) => route.abort('connectionrefused'))
    await page.goto(`/?source=api&run=${HALL_RUN}&autoplay=0#/staff`)
    await expect(page.getByTestId('data-error')).toContainText('Backend API is offline')
    await expect(page.getByText('Illustrative data')).toHaveCount(0)
    await page.unroute('**/api/v1/**')
    await page.getByRole('button', { name: 'Try again' }).click()
    await expect(page.getByTestId('scenario')).toContainText('Hall demo · Illustrative')
    await expect(page.getByTestId('sync-status')).toHaveAttribute('data-state', /match|pending/, { timeout: 10_000 })
    errors.set(page, (errors.get(page) ?? []).filter((e) => !/ERR_CONNECTION_REFUSED|Failed to load resource/.test(e)))
  })
})

test('mobile staff view against the live API @mobile', async ({ browser }) => {
  const ctx = await browser.newContext({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true })
  const page = await ctx.newPage()
  await page.goto(`/?source=api&run=${HALL_RUN}&camera=hall&autoplay=0&t=90000#/staff`)
  await expect(page.getByTestId('sync-status')).toHaveAttribute('data-as-of', '90000', { timeout: 10_000 })
  await expect(page.getByTestId('task-T04')).toHaveAttribute('data-status', 'open')
  expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0)
  await page.screenshot({ path: `${SHOTS}/m390_api_staff_90s.png`, fullPage: true })
  await ctx.close()
})
