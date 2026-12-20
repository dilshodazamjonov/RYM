import { readFileSync } from 'node:fs'
import path from 'node:path'
import { expect, test, type Page } from '@playwright/test'

const consoleErrors = new WeakMap<Page, string[]>()

test.beforeEach(async ({ page }) => {
  const errors: string[] = []
  consoleErrors.set(page, errors)
  page.on('console', (m) => m.type() === 'error' && errors.push(m.text()))
  page.on('pageerror', (e) => errors.push(String(e)))
})

test.afterEach(async ({ page }) => {
  expect(consoleErrors.get(page) ?? []).toEqual([])
})

const time = (page: Page) => page.getByLabel('Replay controls').locator('p.tnum').first()

/** Technical details (run picker, counts, diagnostics) live in the Details sheet. */
async function openDetails(page: Page) {
  await page.getByTestId('details-button').click()
  await expect(page.getByTestId('details-panel')).toBeVisible()
}

/** Seek on the replay page with the 5 s keyboard shortcut (focus on the page body). */
async function seekReplay(page: Page, seconds: number) {
  await page.locator('h1').click()
  await page.keyboard.press('Home')
  for (let i = 0; i < seconds / 5; i += 1) await page.keyboard.press('ArrowRight')
}

async function seekTo(page: Page, seconds: number) {
  const slider = page.getByRole('slider', { name: 'Replay position' }).first()
  await slider.focus()
  await page.keyboard.press('Home')
  for (let i = 0; i < seconds; i += 1) await page.keyboard.press('ArrowRight')
  await expect(slider).toHaveAttribute('aria-valuenow', String(seconds * 1000))
}

test.describe('replay (synthetic sample)', () => {
  test('opens T04 at 35 s, resolves at 50 s, and seeking back undoes actions', async ({ page }) => {
    await page.goto('/?autoplay=0#/replay')
    await expect(page.getByText('Illustration, not camera footage')).toBeVisible()
    await seekTo(page, 34)
    await expect(page.getByTestId('task-T04')).toHaveCount(0)
    await expect(page.getByTestId('scene-status')).toContainText('Vacant')
    await page.keyboard.press('ArrowRight')
    await expect(page.getByTestId('task-T04')).toHaveAttribute('data-status', 'open')
    await expect(page.getByTestId('scene-status')).toContainText('Needs cleaning · 00:00 since alert')

    // Acknowledge at 40 s (keyboard only), then seek back before the action.
    await seekTo(page, 40)
    await page.getByTestId('task-T04').getByRole('button', { name: /Table 04/ }).focus()
    const take = page.getByTestId('task-T04').getByRole('button', { name: 'I’ll take it' })
    if (!(await take.isVisible())) await page.keyboard.press('Enter')
    await take.focus()
    await page.keyboard.press('Enter')
    await expect(page.getByTestId('task-T04')).toHaveAttribute('data-status', 'acknowledged')
    await expect(page.getByTestId('scene-status')).toContainText('In progress')
    await seekTo(page, 39)
    await expect(page.getByTestId('task-T04')).toHaveAttribute('data-status', 'open')
    await seekTo(page, 45)
    await expect(page.getByTestId('task-T04')).toHaveAttribute('data-status', 'open')

    await seekTo(page, 49)
    await expect(page.getByTestId('task-T04')).toHaveAttribute('data-status', 'open')
    await seekTo(page, 50)
    await expect(page.getByTestId('task-T04')).toHaveCount(0)
    await expect(page.getByTestId('scene-status')).toContainText('Clear · confirmed by camera')
    await expect(page.getByTestId('scene')).toHaveAttribute('data-state', 'clear')
  })

  test('switching the left panel keeps the run time; pause freezes it', async ({ page }) => {
    await page.goto('/?autoplay=0#/replay')
    await seekReplay(page, 40)
    await expect(time(page)).toContainText('00:40')
    await page.getByRole('radio', { name: 'Manager' }).click()
    await expect(time(page)).toContainText('00:40')
    await expect(page.getByLabel('Table 04 timing')).toContainText('00:05')
    await page.getByRole('radio', { name: 'Staff queue' }).click()
    await expect(page.getByTestId('task-T04')).toBeVisible()

    await page.getByRole('button', { name: 'Play', exact: true }).click()
    await page.waitForTimeout(400)
    await page.getByRole('button', { name: 'Pause', exact: true }).click()
    const frozen = await time(page).innerText()
    await page.waitForTimeout(600)
    expect(await time(page).innerText()).toBe(frozen)
  })

  test('speed changes the presentation rate, restart restores a clean run', async ({ page }) => {
    await page.goto('/?autoplay=0#/replay')
    await page.getByRole('radio', { name: '10 times speed' }).click()
    // Bound the playing time by wall-clock measurements around the clicks, so a slow
    // machine cannot make a correct 10x clock fail (the old fixed 1 s window was flaky).
    const before = Date.now()
    await page.getByRole('button', { name: 'Play', exact: true }).click()
    const started = Date.now()
    await page.waitForTimeout(1000)
    const pausing = Date.now()
    await page.getByRole('button', { name: 'Pause', exact: true }).click()
    const after = Date.now()
    const value = Number(await page.getByRole('slider', { name: 'Replay position' }).getAttribute('aria-valuenow'))
    // At 10x, replay ms = 10 x playing wall ms: at least the time between the two clicks
    // returning (minus a 200 ms render allowance), at most the whole span.
    expect(value).toBeGreaterThanOrEqual(10 * (pausing - started) - 2000)
    expect(value).toBeLessThanOrEqual(10 * (after - before) + 200)

    await seekTo(page, 40)
    await page.getByTestId('task-T04').getByRole('button', { name: 'I’ll take it' }).click()
    await page.getByRole('button', { name: 'Restart replay' }).click()
    await expect(time(page)).toContainText('00:00')
    await seekTo(page, 40)
    await expect(page.getByTestId('task-T04')).toHaveAttribute('data-status', 'open')
  })

  test('autoplays at 5x by default and reaches the alert once', async ({ page }) => {
    await page.goto('/#/replay')
    await expect(page.getByRole('radio', { name: '5 times speed' })).toHaveAttribute('data-state', 'on')
    await expect(page.getByTestId('task-T04')).toBeVisible({ timeout: 10_000 })
    await expect(page.getByTestId('task-T04')).toHaveCount(1)
  })
})

test.describe('staff and manager', () => {
  test('map and task selection are linked; staff and manager agree', async ({ page }) => {
    await page.goto('/?autoplay=0#/staff')
    await seekTo(page, 40)
    await expect(page.getByRole('heading', { name: 'Floor tasks' })).toBeVisible()
    // Stage 8B: T06's guests sat down at 20 s before clearing, so its request ended: it is a
    // review record in History, not an active task.
    await page.getByRole('tab', { name: /History/ }).click()
    await expect(page.getByTestId('task-T06')).toHaveAttribute('data-status', 'reoccupied')
    await expect(page.getByTestId('task-T06').getByTestId('task-label')).toHaveAttribute('data-term', 'Needs review')
    await page.getByRole('tab', { name: /Active/ }).click()
    const t04 = page.getByTestId('task-T04').getByRole('button', { name: /Table 04/ })
    if ((await t04.getAttribute('aria-expanded')) !== 'true') await t04.click()
    await expect(page.getByTestId('map-T04')).toHaveAttribute('aria-pressed', 'true')
    await page.getByTestId('map-T04').click() // the map toggles the same selection
    await expect(t04).toHaveAttribute('aria-expanded', 'false')
    await page.getByTestId('map-T04').click()
    await expect(t04).toHaveAttribute('aria-expanded', 'true')
    await page.getByTestId('task-T04').getByRole('button', { name: 'Still in use' }).click()
    await expect(page.getByTestId('task-T04')).toHaveAttribute('data-status', 'review')

    const activeTab = await page.getByRole('tab', { name: /Active/ }).innerText()
    const active = Number(activeTab.match(/(\d+)/)![1])
    const occupiedOnMap = await page.locator('[data-testid^="map-T"][aria-label*="ccupied"]').count()

    // The staff role's navigation has no Manager tab: switch views in place (state is kept).
    await page.evaluate(() => (window.location.hash = '#/manager'))
    await expect(page.getByRole('heading', { name: 'Shift overview' })).toBeVisible()
    await expect(page.getByTestId('kpi-Occupied now')).toContainText(`${occupiedOnMap} / 12`)
    await expect(page.getByTestId('kpi-Occupied now')).toContainText(`${active} ${active === 1 ? 'table' : 'tables'} awaiting checks`)
    await expect(page.getByLabel('Replay controls')).toContainText('00:40')
  })

  test('chart switching and seating selection', async ({ page }) => {
    await page.goto('/?autoplay=0#/manager')
    await expect(page.getByText('Peak at 13:00 with 26 entries')).toBeVisible()
    await page.getByRole('radio', { name: 'Queue time' }).click()
    await expect(page.getByRole('heading', { name: 'Queue time' })).toBeVisible()
    await expect(page.getByText(/Longest mean wait at 13:00/)).toBeVisible()
    // Seating use lives in Floor analytics.
    await page.getByRole('navigation', { name: 'Views' }).last().getByRole('link', { name: 'Floor analytics' }).click()
    await page.getByTestId('map-T04').click()
    await expect(page.getByText('Table 04 · 91% occupied')).toBeVisible()
  })

  test('phone shows a short task queue without horizontal overflow @phone', async ({ page }) => {
    await page.goto('/?autoplay=0#/staff')
    await seekTo(page, 40)
    await expect(page.getByTestId('task-T04')).toBeVisible()
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)
    expect(overflow).toBeLessThanOrEqual(0)
    await page.getByRole('link', { name: 'Replay' }).click()
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0)
  })
})

test.describe('contract sample', () => {
  test('regression points from the supplied JSONL', async ({ page }) => {
    await page.goto('/?source=contract&autoplay=0#/replay')
    await expect(page.getByTestId('scenario')).toContainText('Table sample · Producer file')
    await seekTo(page, 75)
    await expect(page.getByTestId('task-T04')).toHaveCount(0)
    await seekTo(page, 76)
    await expect(page.getByTestId('task-T04')).toHaveAttribute('data-status', 'open')
    await seekTo(page, 118)
    await expect(page.getByTestId('task-T04')).toHaveAttribute('data-status', 'open')
    await seekTo(page, 119)
    await expect(page.getByTestId('task-T04')).toHaveCount(0)
    await openDetails(page)
    // Stage 8B: producer durations keep their own meaning; the sample has no inconsistency, so
    // the two former "duration mismatch" notes (a misreading of backdated durations) are gone.
    await expect(page.getByTestId('diagnostics')).toHaveCount(0)
    await page.keyboard.press('Escape')
    await page.getByRole('link', { name: 'Floor tasks' }).click()
    await expect(page.getByText('schematic, not to scale')).toBeVisible()
  })
})

test.describe('API adapter against intercepted responses (no live backend)', () => {
  // Keep these tests hermetic: analytics would otherwise reach whatever backend the
  // dev proxy points at. Live analytics are covered by tests/live (npm run e2e:live).
  test.beforeEach(async ({ page }) => {
    // Stage 5B.2 capability probe: answer like an API with the routes switched off.
    await page.route('**/api/v1/runs/*/media', (route) => route.fulfill({ status: 404, json: { error: { code: 'not_found', message: 'Not Found' } } }))
    await page.route('**/api/v1/runs/*/analytics/**', (route) =>
      route.fulfill({ status: 503, json: { error: { code: 'database_unavailable', message: 'Mocked: analytics not served in this suite' } } }),
    )
  })
  test.afterEach(async ({ page }) => {
    // The mocked 503s above are intentional; the browser logs each one.
    consoleErrors.set(page, (consoleErrors.get(page) ?? []).filter((e) => !e.includes('503') && !e.includes('404')))
  })

  const fixture = readFileSync(path.resolve(import.meta.dirname, '../../src/data/fixtures/contract_sample_table_events.jsonl'), 'utf8')
  const events = fixture
    .trim()
    .split('\n')
    .map((l) => ({ ...JSON.parse(l), schema_version: '1.0', source: 'table_pipeline' }))
  const run = (id: string) => ({
    run_id: id,
    mode: 'recorded',
    status: 'completed',
    started_at_utc: null,
    duration_ms: 125000,
    metadata: {},
    created_at: '2026-12-19T09:00:00Z',
    updated_at: '2026-12-19T09:00:00Z',
  })

  test('reads paginated runs and events, shows provenance and table state', async ({ page }) => {
    const requests: string[] = []
    await page.route('**/api/v1/runs?**', (route) =>
      route.fulfill({ json: { items: [run('demo1')], next_cursor: null } }),
    )
    await page.route('**/api/v1/runs/demo1/events**', (route) => {
      const url = route.request().url()
      requests.push(url)
      if (url.includes('cursor=ev1.p2')) return route.fulfill({ json: { items: events.slice(6) } })
      return route.fulfill({ json: { items: events.slice(0, 6), next_cursor: 'ev1.p2' } })
    })
    await page.goto('/?source=api&autoplay=0#/replay')
    await expect(page.getByTestId('scenario')).toContainText('Dining hall · Scripted')
    await openDetails(page)
    await expect(page.getByText('11 events · 2 pages')).toBeVisible()
    await page.keyboard.press('Escape')
    expect(requests).toHaveLength(2)
    await seekTo(page, 80)
    await expect(page.getByTestId('task-T04')).toHaveAttribute('data-status', 'open')
    await page.evaluate(() => (window.location.hash = '#/manager'))
    // Analytics are mocked as failing: the failure stays visible and nothing is filled in.
    await expect(page.getByTestId('api-problem')).toContainText('nothing is filled in from samples')
    await expect(page.getByText('Backend analytics failed')).toBeVisible()
  })

  test('offline API shows an error and never falls back to sample data', async ({ page }) => {
    await page.route('**/api/v1/**', (route) => route.abort('connectionrefused'))
    await page.goto('/?source=api&autoplay=0#/staff')
    await expect(page.getByTestId('data-error')).toContainText('Backend API is offline')
    await expect(page.getByText('Illustrative data')).toHaveCount(0)
    await expect(page.getByTestId('task-T04')).toHaveCount(0)
    // Errors from the network layer are expected here, not app errors.
    consoleErrors.set(page, [])
  })

  test('a slow response for a previous run cannot overwrite the selected run', async ({ page }) => {
    await page.route('**/api/v1/runs?**', (route) => route.fulfill({ json: { items: [run('slow'), run('fast')], next_cursor: null } }))
    await page.route('**/api/v1/runs/slow/events**', async (route) => {
      await new Promise((r) => setTimeout(r, 1500))
      await route.fulfill({ json: { items: events.map((e) => ({ ...e, run_id: 'slow' })) } }).catch(() => undefined)
    })
    await page.route('**/api/v1/runs/fast/events**', (route) =>
      route.fulfill({ json: { items: events.slice(0, 3).map((e) => ({ ...e, run_id: 'fast' })) } }),
    )
    await page.goto('/?source=api&autoplay=0#/replay')
    await openDetails(page)
    await page.getByRole('combobox', { name: 'Run' }).click()
    await page.getByRole('option', { name: /fast/ }).click()
    await expect(page.getByText('3 events · 1 page')).toBeVisible()
    await page.waitForTimeout(1800)
    await expect(page.getByText('3 events · 1 page')).toBeVisible()
    await expect(page.getByRole('combobox', { name: 'Run' })).toContainText('fast')
    consoleErrors.set(page, [])
  })
})

test.describe('local footage (synthetic test clip generated at test time)', () => {
  test('media drives the run clock and outlines sit on the fitted video rectangle', async ({ page }, testInfo) => {
    const { execFileSync } = await import('node:child_process')
    const clip = testInfo.outputPath('test_pattern_1280x720.mp4')
    try {
      execFileSync('ffmpeg', ['-v', 'error', '-f', 'lavfi', '-i', 'testsrc=size=1280x720:rate=10:duration=60', '-pix_fmt', 'yuv420p', '-y', clip])
    } catch {
      test.skip(true, 'ffmpeg is not available')
    }
    await page.goto('/?source=contract&autoplay=0#/replay')
    await page.getByRole('button', { name: 'Attach footage' }).click()
    await page.getByLabel('Video file').setInputFiles(clip)
    await page.getByLabel('Clip offset (ms)').fill('70000')
    await page.getByRole('checkbox').check()
    await page.getByRole('dialog').getByRole('button', { name: 'Attach footage' }).click()
    await expect(page.getByText(/Local footage · run demo1 · camera hall/)).toBeVisible()
    await expect(page.getByTestId('footage')).toHaveAttribute('data-check', 'ok')

    const video = page.locator('video')
    await expect.poll(() => video.evaluate((v: HTMLVideoElement) => v.readyState)).toBeGreaterThan(0)
    // The overlay must cover exactly the object-fit: contain rectangle of the 16:9 video.
    const geometry = await page.evaluate(() => {
      const v = document.querySelector('video')!.getBoundingClientRect()
      const s = document.querySelector('video + svg')!.getBoundingClientRect()
      return { vw: v.width, vh: v.height, sw: s.width, sh: s.height, sx: s.x - v.x, sy: s.y - v.y }
    })
    expect(Math.abs(geometry.sw / geometry.sh - 1280 / 720)).toBeLessThan(0.01)
    expect(Math.abs(geometry.sx * 2 + geometry.sw - geometry.vw)).toBeLessThan(2)
    expect(Math.abs(geometry.sy * 2 + geometry.sh - geometry.vh)).toBeLessThan(2)

    // Seek to 76 s run time = 6 s into the clip: the incident opens.
    await seekTo(page, 76)
    await expect.poll(() => video.evaluate((v: HTMLVideoElement) => Math.round(v.currentTime))).toBe(6)
    await expect(page.getByTestId('task-T04')).toHaveAttribute('data-status', 'open')
    await page.getByRole('radio', { name: '2 times speed' }).click()
    await expect.poll(() => video.evaluate((v: HTMLVideoElement) => v.playbackRate)).toBe(2)
    await page.getByRole('button', { name: 'Play', exact: true }).click()
    await page.waitForTimeout(1200)
    await page.getByRole('button', { name: 'Pause', exact: true }).click()
    const runMs = Number(await page.getByRole('slider', { name: 'Replay position' }).getAttribute('aria-valuenow'))
    const videoMs = await video.evaluate((v: HTMLVideoElement) => v.currentTime * 1000)
    expect(Math.abs(runMs - (70000 + videoMs))).toBeLessThan(150)
    expect(runMs).toBeGreaterThan(77000)

    await page.getByRole('button', { name: 'Detach' }).click()
    await expect(page.getByText('Illustration, not camera footage')).toBeVisible()
    consoleErrors.set(page, (consoleErrors.get(page) ?? []).filter((e) => !/blob:/.test(e)))
  })
})
