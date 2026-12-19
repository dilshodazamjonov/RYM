/**
 * Stage 6 LIVE suite: real Vite -> FastAPI (5B.2 on) -> PostgreSQL, two independent
 * browser contexts. Successful requests are never intercepted; only the explicit
 * outage/timeout tests block or drop specific requests.
 */
import { expect, test, type APIRequestContext, type Browser, type BrowserContext, type Page } from '@playwright/test'

const HALL = 'demo1'
const D = 's4c_main_D_botsort_R'
const INC = 'inc_T04_76000_d086020f'
const SHOTS = process.env.LIVE_SHOTS ?? 'screenshots/s6/live'

type Json = Record<string, any> // eslint-disable-line @typescript-eslint/no-explicit-any

async function api(request: APIRequestContext, route: string): Promise<Json> {
  const res = await request.get(route)
  expect(res.status(), `${route} -> HTTP ${res.status()}`).toBe(200)
  return (await res.json()) as Json
}

async function newClient(browser: Browser, actor: string): Promise<{ ctx: BrowserContext; page: Page; errors: string[] }> {
  const ctx = await browser.newContext({ viewport: { width: 1366, height: 768 } })
  await ctx.addInitScript((a) => window.localStorage.setItem('rym.actor', a), actor)
  const page = await ctx.newPage()
  const errors: string[] = []
  page.on('console', (m) => m.type() === 'error' && errors.push(m.text()))
  page.on('pageerror', (e) => errors.push(String(e)))
  return { ctx, page, errors }
}

let nonce = 0
async function openAt(page: Page, t: number, view: 'staff' | 'replay' | 'manager', session?: string, run = HALL, camera = 'hall') {
  nonce += 1
  const s = session ? `&session=${session}` : ''
  await page.goto(`/?source=api&run=${run}&camera=${camera}${s}&t=${t}&n=${nonce}#/${view}`)
  await expect(page.getByTestId('sync-status')).toHaveAttribute('data-as-of', String(t), { timeout: 10_000 })
  if (session) await expect(page.getByTestId('shared-session').first()).toHaveAttribute('data-session', session, { timeout: 10_000 })
}

async function startSession(page: Page): Promise<string> {
  await page.getByRole('button', { name: /Start shared session|New clean session/ }).first().click()
  const bar = page.getByTestId('shared-session').first()
  await expect(bar).toHaveAttribute('data-session', /^rs_/, { timeout: 10_000 })
  return (await bar.getAttribute('data-session')) as string
}

const t04 = (page: Page) => page.getByTestId('task-T04')

async function boardState(request: APIRequestContext, session: string, asOf: number): Promise<Json> {
  return api(request, `/api/v1/runs/${HALL}/incidents/${INC}/actions?session_id=${session}&camera_id=hall&as_of_ms=${asOf}`)
}

test.describe.configure({ mode: 'serial' })

test('shared T04 workflow across two browsers', async ({ browser, request }) => {
  const a = await newClient(browser, 'staff-alpha')
  const b = await newClient(browser, 'staff-bravo')

  await openAt(a.page, 31000, 'staff')
  const session = await startSession(a.page)
  await expect(a.page.getByTestId('map-T04')).toHaveAttribute('data-state', 'dirty')
  expect((await api(request, `/api/v1/runs/${HALL}/analytics/tables?as_of_ms=31000&camera_id=hall`)).tables.find((t: Json) => t.table_id === 'T04').current_state).toBe('dirty')

  await openAt(a.page, 75999, 'staff', session)
  await expect(t04(a.page)).toHaveCount(0)
  await openAt(a.page, 76000, 'staff', session)
  await expect(a.page.locator('[data-testid^="task-T"][data-status]')).toHaveCount(1)
  await expect(t04(a.page)).toHaveAttribute('data-status', 'open')
  await a.page.screenshot({ path: `${SHOTS}/t04_open_76s.png` })

  // Claim at 80 000.
  await openAt(a.page, 80000, 'staff', session)
  await t04(a.page).getByRole('button', { name: 'I’ll take it' }).click()
  await expect(a.page.getByTestId('action-notice')).toContainText('Stored: taken by staff-alpha')
  await expect(t04(a.page).getByTestId('task-label')).toContainText('In progress · staff-alpha (you)')

  // 90 000: both clients see the assignment and 14 s since the alert.
  await openAt(a.page, 90000, 'staff', session)
  await openAt(b.page, 90000, 'staff', session)
  for (const c of [a, b]) {
    await expect(t04(c.page)).toHaveAttribute('data-status', 'acknowledged')
    await expect(t04(c.page).getByTestId('task-label')).toContainText('staff-alpha')
    await expect(t04(c.page).getByTestId('task-timer')).toHaveAttribute('data-ms', '14000')
  }
  await expect(b.page.getByTestId('actor-id')).toHaveText('staff-bravo')
  const st90 = await boardState(request, session, 90000)
  expect(st90).toMatchObject({ staff_status: 'assigned', elapsed_since_open_ms: 14000, assignment: { actor_id: 'staff-alpha', acknowledged_at_ms: 80000 } })
  await b.page.screenshot({ path: `${SHOTS}/t04_assigned_90s_client_b.png` })

  // B reloads, rewinds to 79 000: open and unassigned (hidden, not deleted), then seeks forward.
  await openAt(b.page, 79000, 'staff', session)
  await expect(t04(b.page)).toHaveAttribute('data-status', 'open')
  const st79 = await boardState(request, session, 79000)
  expect(st79).toMatchObject({ staff_status: 'open_unassigned', hidden_later_actions: 1, assignment: null })
  const slider = b.page.getByRole('slider', { name: 'Replay position' })
  await slider.focus()
  for (let i = 0; i < 11; i += 1) await b.page.keyboard.press('ArrowRight')
  await expect(slider).toHaveAttribute('aria-valuenow', '90000')
  await expect(t04(b.page)).toHaveAttribute('data-status', 'acknowledged', { timeout: 10_000 })

  // Stays open at 118 999; camera confirmation at 119 000 resolves it once.
  await openAt(a.page, 118999, 'staff', session)
  await expect(t04(a.page)).toHaveAttribute('data-status', 'acknowledged')
  await openAt(a.page, 119000, 'replay', session)
  await expect(t04(a.page)).toHaveCount(0)
  await a.page.getByRole('tab', { name: /History/ }).click()
  await expect(a.page.getByRole('tab', { name: /History/ })).toContainText('History · 1')
  if (!(await a.page.getByTestId('alert-to-resolution').isVisible())) await t04(a.page).getByRole('button', { name: /Table 04/ }).click()
  await expect(a.page.getByTestId('alert-to-resolution')).toHaveText('43s')
  await expect(a.page.getByTestId('dirty-to-resolution')).toHaveText('1m 28s')
  await a.page.mouse.move(5, 760)
  await a.page.waitForTimeout(400)
  await a.page.screenshot({ path: `${SHOTS}/t04_resolved_119s.png` })
  const st119 = await boardState(request, session, 119000)
  expect(st119.staff_status).toBe('resolved')

  for (const c of [a, b]) expect(c.errors).toEqual([])
  await a.ctx.close()
  await b.ctx.close()
})

test('simultaneous claims: exactly one wins, the other is told who has it', async ({ browser, request }) => {
  const a = await newClient(browser, 'staff-alpha')
  const b = await newClient(browser, 'staff-bravo')
  await openAt(a.page, 80000, 'staff')
  const session = await startSession(a.page)
  await openAt(a.page, 80000, 'staff', session)
  await openAt(b.page, 80000, 'staff', session)
  await Promise.all([
    t04(a.page).getByRole('button', { name: 'I’ll take it' }).click(),
    t04(b.page).getByRole('button', { name: 'I’ll take it' }).click(),
  ])
  const st = await boardState(request, session, 80000)
  expect(st.staff_status).toBe('assigned')
  const winner = st.assignment.actor_id as string
  const loser = winner === 'staff-alpha' ? b : a
  const won = winner === 'staff-alpha' ? a : b
  await expect(won.page.getByTestId('action-notice')).toContainText(`taken by ${winner}`)
  await expect(loser.page.getByTestId('action-error')).toContainText(`Already taken by ${winner}`)
  await expect(t04(loser.page).getByTestId('task-label')).toContainText(winner, { timeout: 10_000 })
  expect(st.history).toHaveLength(1)
  for (const c of [a, b]) expect(c.errors.filter((e) => !e.includes('409'))).toEqual([])
  await a.ctx.close()
  await b.ctx.close()
})

test('a write that times out is retried with the same idempotency key and stored once', async ({ browser, request }) => {
  const a = await newClient(browser, 'staff-alpha')
  await openAt(a.page, 85000, 'staff')
  const session = await startSession(a.page)
  await openAt(a.page, 85000, 'staff', session)
  const keys: string[] = []
  // First attempt never reaches the server (connection drop); the UI must not claim success.
  await a.page.route('**/incidents/*/actions', async (route) => {
    if (route.request().method() === 'POST') {
      keys.push(JSON.parse(route.request().postData() ?? '{}').idempotency_key)
      await route.abort('connectionreset')
    } else await route.continue()
  })
  await t04(a.page).getByRole('button', { name: 'Still in use' }).click()
  await expect(a.page.getByTestId('action-error')).toContainText('Not confirmed')
  await expect(t04(a.page)).toHaveAttribute('data-status', 'open')
  await a.page.unroute('**/incidents/*/actions')
  // Retry: same key; then a duplicate POST with that key is replayed, not stored again.
  const posted: string[] = []
  a.page.on('request', (r) => r.method() === 'POST' && r.url().includes('/actions') && posted.push(JSON.parse(r.postData() ?? '{}').idempotency_key))
  await a.page.getByRole('button', { name: 'Retry same action' }).click()
  await expect(a.page.getByTestId('action-notice')).toContainText('review requested by staff-alpha')
  await expect(t04(a.page)).toHaveAttribute('data-status', 'review')
  expect(posted).toEqual([keys[0]])
  const dup = await request.post(`/api/v1/runs/${HALL}/incidents/${INC}/actions`, {
    data: { session_id: session, camera_id: 'hall', action_type: 'still_in_use', actor_id: 'staff-alpha', recording_ts_ms: 85000, idempotency_key: keys[0] },
  })
  expect(dup.status()).toBe(200)
  expect((await dup.json()).replayed).toBe(true)
  const st = await boardState(request, session, 90000)
  expect(st).toMatchObject({ staff_status: 'review_requested' })
  expect(st.history).toHaveLength(1)

  // A second client sees the review.
  const b = await newClient(browser, 'staff-bravo')
  await openAt(b.page, 90000, 'staff', session)
  await expect(t04(b.page)).toHaveAttribute('data-status', 'review')
  await expect(t04(b.page).getByTestId('task-label')).toContainText('Review: still in use')
  expect(a.errors.filter((e) => !/ERR_CONNECTION|Failed to load/.test(e))).toEqual([])
  await a.ctx.close()
  await b.ctx.close()
})

test('a response lost after the server stored it is reconciled, not duplicated', async ({ browser, request }) => {
  const a = await newClient(browser, 'staff-alpha')
  await openAt(a.page, 80000, 'staff')
  const session = await startSession(a.page)
  await openAt(a.page, 80000, 'staff', session)
  await a.page.route('**/incidents/*/actions', async (route) => {
    if (route.request().method() !== 'POST') return route.continue()
    await route.fetch() // the server stores it…
    await route.abort('connectionreset') // …but the browser never sees the answer
  })
  await t04(a.page).getByRole('button', { name: 'I’ll take it' }).click()
  // The board read then shows the stored claim, which clears the uncertainty.
  await expect(t04(a.page)).toHaveAttribute('data-status', 'acknowledged', { timeout: 10_000 })
  await expect(a.page.getByTestId('action-error')).toHaveCount(0, { timeout: 10_000 })
  const st = await boardState(request, session, 80000)
  expect(st.history).toHaveLength(1)
  await a.page.unroute('**/incidents/*/actions')
  await a.ctx.close()
})

test('a clean session starts empty and leaves the earlier one intact', async ({ browser, request }) => {
  const a = await newClient(browser, 'staff-alpha')
  await openAt(a.page, 80000, 'staff')
  const first = await startSession(a.page)
  await openAt(a.page, 80000, 'staff', first)
  await t04(a.page).getByRole('button', { name: 'I’ll take it' }).click()
  await expect(t04(a.page)).toHaveAttribute('data-status', 'acknowledged')
  const second = await startSession(a.page)
  expect(second).not.toBe(first)
  await openAt(a.page, 90000, 'staff', second)
  await expect(t04(a.page)).toHaveAttribute('data-status', 'open')
  expect((await boardState(request, second, 90000)).staff_status).toBe('open_unassigned')
  expect((await boardState(request, first, 90000)).staff_status).toBe('assigned')
  // Reload keeps the selected session.
  await a.page.reload()
  await expect(a.page.getByTestId('shared-session').first()).toHaveAttribute('data-session', second)
  await a.ctx.close()
})

test('API outage: visible error, no local success, recovery after retry', async ({ browser }) => {
  const a = await newClient(browser, 'staff-alpha')
  await openAt(a.page, 80000, 'staff')
  const session = await startSession(a.page)
  await openAt(a.page, 80000, 'staff', session)
  await a.page.route('**/api/v1/**', (route) => route.abort('connectionrefused'))
  await t04(a.page).getByRole('button', { name: 'I’ll take it' }).click()
  await expect(a.page.getByTestId('action-error')).toContainText('Not confirmed')
  await expect(t04(a.page)).toHaveAttribute('data-status', 'open')
  await expect(a.page.getByTestId('api-problem')).toBeVisible({ timeout: 10_000 })
  await expect(a.page.getByText('Table sample · Illustrated')).toHaveCount(0)
  await a.page.unroute('**/api/v1/**')
  await a.page.getByRole('button', { name: 'Retry same action' }).click()
  await expect(t04(a.page)).toHaveAttribute('data-status', 'acknowledged', { timeout: 10_000 })
  await a.ctx.close()
})

test.describe('café recording, pipeline D', () => {
  test('direct Manager visit opens a labelled full-recording summary that matches the API', async ({ page, request }) => {
    await page.goto(`/?source=api&run=${D}&camera=G421#/manager`)
    await expect(page.getByTestId('manager-scope')).toHaveAttribute('data-mode', 'summary', { timeout: 10_000 })
    await expect(page.getByTestId('manager-scope')).toContainText('Full-recording summary · 00:00–05:00')
    const v = (await api(request, `/api/v1/runs/${D}/analytics/visitors?as_of_ms=300000&camera_id=G421`)).cameras[0]
    expect(v).toMatchObject({ entries: 2, exits: 1, cashier_visit_events: 11, tracks_with_cashier_visit: 10 })
    await expect(page.getByTestId('kpi-entries')).toContainText('2')
    await expect(page.getByTestId('kpi-counter')).toContainText('11')
    await expect(page.getByTestId('kpi-counter')).toContainText('10 tracker identities')
    await expect(page.getByTestId('kpi-exits')).toContainText('low confidence')
    const h = await api(request, `/api/v1/runs/${D}/analytics/heatmap?as_of_ms=300000&from_ms=0&grid_w=32&grid_h=18&camera_id=G421`)
    expect(h.mass_check.equal).toBe(true)
    const total = (h.total_person_seconds as number).toLocaleString('en-US', { minimumFractionDigits: 1, maximumFractionDigits: 1 })
    await expect(page.getByTestId('heatmap-total')).toContainText(`${total} person-seconds · 0:00–05:00`)
    await expect(page.getByTestId('evaluation')).toContainText('5 of 8')
    await page.screenshot({ path: `${SHOTS}/d_summary_heatmap.png`, fullPage: true })

    // Explicit t=0: nothing from the future.
    await page.goto(`/?source=api&run=${D}&camera=G421&t=0#/manager`)
    await expect(page.getByTestId('manager-scope')).toHaveAttribute('data-mode', 'replay')
    await expect(page.getByTestId('sync-status')).toHaveAttribute('data-as-of', '0', { timeout: 10_000 })
    await expect(page.getByTestId('kpi-entries')).toContainText('No entries yet')
    await expect(page.getByTestId('arrivals-summary')).toContainText('No entries yet')
    // At 3:00: one entry, heatmap limited to bins ended by the playhead.
    await page.goto(`/?source=api&run=${D}&camera=G421&t=180000#/manager`)
    await expect(page.getByTestId('sync-status')).toHaveAttribute('data-as-of', '180000', { timeout: 10_000 })
    await expect(page.getByTestId('kpi-entries')).toContainText('1')
    const h180 = await api(request, `/api/v1/runs/${D}/analytics/heatmap?as_of_ms=180000&from_ms=0&grid_w=32&grid_h=18&camera_id=G421`)
    const t180 = (h180.total_person_seconds as number).toLocaleString('en-US', { minimumFractionDigits: 1, maximumFractionDigits: 1 })
    await expect(page.getByTestId('heatmap-total')).toContainText(`${t180} person-seconds · 0:00–03:00`)
  })

  test('café replay follows the verified recording: offset, seek, speed, rewind, excerpt', async ({ page }) => {
    await openAt(page, 177000, 'replay', undefined, D, 'G421')
    await page.getByRole('button', { name: 'Play the recording' }).click()
    await expect(page.getByTestId('footage')).toHaveAttribute('data-check', 'ok', { timeout: 20_000 })
    await expect(page.getByTestId('footage')).toHaveAttribute('data-offset', '0')
    const video = page.locator('video')
    await expect.poll(() => video.evaluate((v: HTMLVideoElement) => Math.round(v.currentTime * 10) / 10)).toBe(177)
    await expect(page.getByTestId('door-live')).toContainText('Entries · right door1')
    // Second entry at 210.7 s.
    const slider = page.getByRole('slider', { name: 'Replay position' })
    await slider.focus()
    for (let i = 0; i < 34; i += 1) await page.keyboard.press('ArrowRight')
    await expect.poll(() => video.evaluate((v: HTMLVideoElement) => Math.round(v.currentTime))).toBe(211)
    await expect(page.getByTestId('door-live')).toContainText('Entries · right door2', { timeout: 10_000 })
    // Speed: 2x for ~1.5 s moves the run clock ~3 s, matching the video.
    await page.getByRole('radio', { name: '2 times speed' }).click()
    await expect.poll(() => video.evaluate((v: HTMLVideoElement) => v.playbackRate)).toBe(2)
    await page.getByRole('button', { name: 'Play', exact: true }).click()
    await page.waitForTimeout(1500)
    await page.getByRole('button', { name: 'Pause', exact: true }).click()
    const run = Number(await slider.getAttribute('aria-valuenow'))
    const vid = await video.evaluate((v: HTMLVideoElement) => v.currentTime * 1000)
    expect(Math.abs(run - vid)).toBeLessThan(150)
    expect(run).toBeGreaterThan(212000)
    // Rewind before the first entry (focus the scrubber again after the Pause click).
    await slider.focus()
    for (let i = 0; i < 40; i += 1) await page.keyboard.press('ArrowLeft')
    await expect.poll(() => video.evaluate((v: HTMLVideoElement) => v.currentTime)).toBeLessThan(177)
    await expect(page.getByTestId('door-live')).toContainText('Entries · right door0', { timeout: 10_000 })
    await page.getByRole('button', { name: 'Detach' }).click()

    // Excerpt: run 182 s is video 10 s (offset 172 000 applied once).
    await openAt(page, 182000, 'replay', undefined, D, 'G421')
    await page.getByRole('button', { name: /Café excerpt/ }).click()
    await expect(page.getByTestId('footage')).toHaveAttribute('data-check', 'ok', { timeout: 20_000 })
    await expect(page.getByTestId('footage')).toHaveAttribute('data-offset', '172000')
    await expect.poll(() => page.locator('video').evaluate((v: HTMLVideoElement) => Math.round(v.currentTime))).toBe(10)
    await page.getByRole('button', { name: 'Detach' }).click()

    // Back on the full recording at 3:02 for the presentation capture.
    await page.getByRole('button', { name: 'Play the recording' }).click()
    await expect(page.getByTestId('footage')).toHaveAttribute('data-check', 'ok', { timeout: 20_000 })
    await expect.poll(() => page.locator('video').evaluate((v: HTMLVideoElement) => Math.round(v.currentTime))).toBe(182)
    await page.waitForTimeout(600)
    await page.screenshot({ path: `${SHOTS}/d_cafe_replay_182s.png` })

    // Café footage is never offered on hall table events.
    await openAt(page, 90000, 'replay')
    await expect(page.getByRole('button', { name: 'Play the recording' })).toHaveCount(0)
    await expect(page.getByText('Illustration, not camera footage')).toBeVisible()
  })
})

const BOX_CLIP = 'rym_cafe_G421_D_172-230s_boxes.mp4'

test.describe('RYM 6A box clip on run D (local recording)', () => {
  type Door = { asOf: number; entries: number; counter: number }
  async function door(page: Page): Promise<Door> {
    const el = page.getByTestId('door-live')
    return {
      asOf: Number(await el.getAttribute('data-as-of')),
      entries: Number(await el.getAttribute('data-entries')),
      counter: Number(await el.getAttribute('data-counter')),
    }
  }
  /** Open the replay at a run time and attach the box clip: the clock seeks the clip to it. */
  async function attachAt(page: Page, runMs: number): Promise<void> {
    await openAt(page, runMs, 'replay', undefined, D, 'G421')
    await page.getByRole('button', { name: /Café excerpt 2:52–3:50 with tracker boxes/ }).click()
    await expect(page.getByTestId('footage')).toHaveAttribute('data-check', 'ok', { timeout: 20_000 })
    await expect(page.getByTestId('footage')).toHaveAttribute('data-offset', '172000')
    await expect.poll(() => clipMs(page)).toBe(runMs - 172000)
    await expect(page.getByTestId('door-live')).toHaveAttribute('data-as-of', String(runMs), { timeout: 10_000 })
  }
  const clipMs = (page: Page) => page.locator('video').evaluate((v: HTMLVideoElement) => Math.round(v.currentTime * 1000))
  async function apiAt(request: APIRequestContext, asOf: number): Promise<{ entries: number; counter: number }> {
    const v = await api(request, `/api/v1/runs/${D}/analytics/visitors?camera_id=G421&as_of_ms=${asOf}`)
    const cam = (v.cameras as Json[])[0]!
    return { entries: cam.entries as number, counter: cam.cashier_visit_events as number }
  }

  test('offset applied once, entry steps, seek, pause, speed and counters match the API', async ({ page, request }) => {
    const errors: string[] = []
    page.on('pageerror', (e) => errors.push(String(e)))
    await openAt(page, 172000, 'replay', undefined, D, 'G421')
    // The superseded 4C excerpt is not offered while the verified box clip is present.
    await expect(page.getByRole('button', { name: /Demo excerpt/ })).toHaveCount(0)
    await attachAt(page, 172000)
    const meta = await page.locator('video').evaluate((v: HTMLVideoElement) => [v.videoWidth, v.videoHeight, Math.round(v.duration * 1000)])
    expect(meta).toEqual([1920, 1072, 58000])
    // No counter caveat on this clip (it draws no counters); its own note says what is drawn.
    await expect(page.getByTestId('overlay-note')).toContainText('tracker boxes')
    await expect(page.getByTestId('overlay-note')).not.toContainText('Burned-in counters')

    // Clip start = run 172 s: 7 counter interactions so far (11 over the whole recording).
    expect(await door(page)).toEqual({ asOf: 172000, entries: 0, counter: 7 })
    expect(await apiAt(request, 172000)).toEqual({ entries: 0, counter: 7 })

    // Scrub forward 10 s: clip 10 s = run 182 s (offset applied once, not twice).
    const slider = page.getByRole('slider', { name: 'Replay position' })
    await slider.focus()
    for (let i = 0; i < 10; i += 1) await page.keyboard.press('ArrowRight')
    await expect(slider).toHaveAttribute('aria-valuenow', '182000')
    await expect.poll(() => clipMs(page)).toBe(10000)
    await expect(page.getByTestId('door-live')).toHaveAttribute('data-as-of', '182000', { timeout: 10_000 })
    expect(await door(page)).toMatchObject({ entries: 1, counter: 7 })
    await page.screenshot({ path: `${SHOTS}/d_box_clip_182s.png` })

    // Entry steps at clip 5.0 s (run 177.0 s) and 38.7 s (run 210.7 s), against the API.
    for (const [before, at, n] of [[176900, 177000, 1], [210600, 210700, 2]] as const) {
      await attachAt(page, before)
      expect((await door(page)).entries).toBe(n - 1)
      expect((await apiAt(request, before)).entries).toBe(n - 1)
      await attachAt(page, at)
      expect(await clipMs(page)).toBe(at - 172000)
      expect((await door(page)).entries).toBe(n)
      expect((await apiAt(request, at)).entries).toBe(n)
    }

    // Backward seek (scrubber, whole-second steps) from 210.7 s to about 181 s: one entry again.
    await slider.focus()
    for (let i = 0; i < 30; i += 1) await page.keyboard.press('ArrowLeft')
    const back = Number(await slider.getAttribute('aria-valuenow'))
    expect(back).toBeGreaterThan(177000)
    expect(back).toBeLessThan(182000)
    await expect.poll(() => clipMs(page)).toBe(back - 172000)
    await expect(page.getByTestId('door-live')).toHaveAttribute('data-as-of', String(back), { timeout: 10_000 })
    expect(await door(page)).toMatchObject({ entries: 1, counter: 7 })
    expect(await apiAt(request, back)).toEqual({ entries: 1, counter: 7 })

    // Play at 2x, pause: the run clock and the video agree; pausing freezes both.
    await page.getByRole('radio', { name: '2 times speed' }).click()
    await expect.poll(() => page.locator('video').evaluate((v: HTMLVideoElement) => v.playbackRate)).toBe(2)
    await page.getByRole('button', { name: 'Play', exact: true }).click()
    await page.waitForTimeout(1500)
    await page.getByRole('button', { name: 'Pause', exact: true }).click()
    const run = Number(await slider.getAttribute('aria-valuenow'))
    expect(Math.abs(run - (172000 + (await clipMs(page))))).toBeLessThan(150)
    expect(run).toBeGreaterThan(182000)
    await page.waitForTimeout(700)
    expect(Number(await slider.getAttribute('aria-valuenow'))).toBe(run)

    // Last frame of the clip (57.966 s = run 229 966 ms): both entries, 9 counter interactions.
    await attachAt(page, 229966)
    expect(await door(page)).toMatchObject({ entries: 2, counter: 9 })
    expect(await apiAt(request, 229966)).toEqual({ entries: 2, counter: 9 })
    await page.screenshot({ path: `${SHOTS}/d_box_clip_end.png` })
    expect(errors).toEqual([])

    // The full-recording summary stays separate: 11 counter interactions over 0–5:00.
    await page.goto(`/?source=api&run=${D}&camera=G421&n=box#/manager`)
    await expect(page.getByTestId('manager-scope')).toHaveAttribute('data-mode', 'summary', { timeout: 10_000 })
    await expect(page.getByTestId('kpi-counter')).toContainText('11')
  })

  test('a wrong clip is refused even under the verified name', async ({ page }) => {
    const old = process.env.RYM_OLD_EXCERPT
    test.skip(!old, 'set RYM_OLD_EXCERPT to the 4C demo excerpt to run the wrong-clip check')
    const { mkdtempSync, copyFileSync, rmSync } = await import('node:fs')
    const { tmpdir } = await import('node:os')
    const dir = mkdtempSync(`${tmpdir()}/rym-wrong-`)
    const renamed = `${dir}/${BOX_CLIP}`
    copyFileSync(old!, renamed) // the 4C excerpt (57.933 s) posing as the box clip (58.000 s)
    const unnamed = `${dir}/cafe_clip.mp4`
    copyFileSync(old!, unnamed) // same camera and resolution, but not a verified file name
    try {
      for (const [file, reason] of [
        [renamed, /57\.93 s; the verified rym_cafe_G421_D_172-230s_boxes\.mp4 is 1920×1072, 58\.00 s/],
        [unnamed, /Only the verified recordings of this run can be used/],
      ] as const) {
        await openAt(page, 182000, 'replay', undefined, D, 'G421')
        await page.getByRole('button', { name: 'Attach footage' }).click()
        await page.locator('#footage-file').setInputFiles(file)
        await page.locator('#footage-offset').fill('172000')
        await page.getByRole('checkbox').check()
        await page.getByRole('button', { name: 'Attach footage' }).last().click()
        await expect(page.getByTestId('footage')).toHaveAttribute('data-check', 'refused', { timeout: 20_000 })
        await expect(page.getByTestId('footage-refused')).toContainText(reason)
      }
    } finally {
      rmSync(dir, { recursive: true, force: true }) // copies of local footage never stay in /tmp
    }
  })
})
