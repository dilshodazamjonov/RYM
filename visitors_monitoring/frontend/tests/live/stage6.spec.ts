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

async function startSession(page: Page, click = true): Promise<string> {
  if (click) await page.getByRole('button', { name: /Start shared session|New clean session/ }).first().click()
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
  await expect(t04(b.page).getByTestId('task-label')).toContainText('Needs review · still in use')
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
  await a.page.getByRole('button', { name: /Start shared session|New clean session/ }).first().click()
  // Wait for the new session to replace the first one before reading it (no race on the old id).
  await expect(a.page.getByTestId('shared-session').first()).not.toHaveAttribute('data-session', first, { timeout: 10_000 })
  const second = await startSession(a.page, false)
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

test.describe('café recording, pipeline D (6D Manager and Replay)', () => {
  type Cam = { entries: number; cashier_visit_events: number; exits: number; tracks_with_cashier_visit: number }
  async function visitorsAt(request: APIRequestContext, asOf: number): Promise<Cam> {
    return (await api(request, `/api/v1/runs/${D}/analytics/visitors?as_of_ms=${asOf}&camera_id=G421`)).cameras[0] as Cam
  }
  async function heatAt(request: APIRequestContext, asOf: number): Promise<Json> {
    return api(request, `/api/v1/runs/${D}/analytics/heatmap?as_of_ms=${asOf}&from_ms=0&grid_w=32&grid_h=18&camera_id=G421`)
  }
  /**
   * Time spent (Stage 8D): one sharp cell per API grid cell for the same instant; the cells whose
   * centre lies inside the service counter (x < 0.18, y >= 0.6) are hidden as a drawing mask only.
   * Visits by area shows the API's qualified counter stays on the counter.
   */
  async function expectMapMatchesApi(page: Page, request: APIRequestContext, asOf: number) {
    const h = await heatAt(request, asOf)
    const cellsApi = h.cells as number[][]
    let nonEmpty = 0
    let masked = 0
    cellsApi.forEach((row, r) =>
      row.forEach((v, c) => {
        if (v <= 0) return
        nonEmpty += 1
        if ((c + 0.5) / 32 < 0.18 && (r + 0.5) / 18 >= 0.6) masked += 1
      }),
    )
    expect(nonEmpty).toBeGreaterThan(masked)
    if ((await page.getByTestId('cafe-map').getAttribute('data-layer')) !== 'time') await page.getByTestId('layer-time').click()
    const cells = page.getByTestId('heat-cells')
    await expect(cells).toHaveAttribute('data-total', String(h.total_person_seconds), { timeout: 10_000 })
    await expect(cells).toHaveAttribute('data-grid', '32x18')
    await expect(cells).toHaveAttribute('data-masked', String(masked))
    await expect(cells).toHaveAttribute('data-heat-cells', String(nonEmpty - masked))
    await expect(cells.locator('rect[data-v]')).toHaveCount(nonEmpty - masked)
    await expect(page.getByTestId('heatmap-scope')).toContainText(`00:00–${clock(asOf)}`)
    // The map's counter figure is the counter visit events at the same instant (the card's figure).
    await expect(page.getByTestId('map-counter-visits')).toHaveText(String((await visitorsAt(request, asOf)).cashier_visit_events))
    await page.getByTestId('layer-traffic').click()
    await expect(page.getByTestId('cafe-map')).toHaveAttribute('data-layer', 'traffic')
  }
  const clock = (ms: number) => `${String(Math.floor(ms / 60000)).padStart(2, '0')}:${String(Math.floor((ms % 60000) / 1000)).padStart(2, '0')}`
  async function figures(page: Page): Promise<[string | null, string | null]> {
    return [await page.getByTestId('kpi-entries').getAttribute('data-value'), await page.getByTestId('kpi-counter').getAttribute('data-value')]
  }

  test('direct Manager visit: full period, time spent over the café layout, plain business wording', async ({ page, request }) => {
    const errors: string[] = []
    page.on('pageerror', (e) => errors.push(String(e)))
    await page.goto(`/?source=api&run=${D}&camera=G421#/manager`)
    await expect(page.getByTestId('manager-scope')).toHaveAttribute('data-mode', 'summary', { timeout: 10_000 })
    await expect(page.getByTestId('scope-text')).toHaveText('Café · Recorded · 5 min · Full period')
    expect(await visitorsAt(request, 300000)).toMatchObject({ entries: 2, exits: 1, cashier_visit_events: 11, tracks_with_cashier_visit: 10 })
    await expect.poll(() => figures(page)).toEqual(['2', '11'])
    await expect(page.getByTestId('kpi-entries')).toContainText('Right entrance')
    await expect(page.getByTestId('kpi-counter')).toContainText('Includes repeat visits')
    await expect(page.getByTestId('cafe-map')).toHaveAttribute('data-layer', 'time')
    await expect(page.getByTestId('cafe-layout')).toBeVisible()
    await expect(page.getByText('Approximate café layout')).toBeVisible()
    await expect(page.getByText('Less time', { exact: true })).toBeVisible()
    await expect(page.getByText('More time', { exact: true })).toBeVisible()
    await expect(page.getByTestId('map-note')).toContainText('The staff side of the counter is hidden.')
    await expect(page.getByTestId('map-counter')).toBeVisible()
    await page.getByTestId('layer-traffic').click()
    await expect(page.getByTestId('traffic-legend')).toHaveText('Labels: recorded visits per area, not positions')
    await expect(page.getByTestId('heat-legend')).toHaveCount(0)
    await expect(page.getByTestId('map-note')).toContainText('not unique customers')
    await expectMapMatchesApi(page, request, 300000)
    // Latest five relevant events, newest first, plus Show all.
    const items = page.getByTestId('activity-list').locator('li')
    await expect(items).toHaveCount(5)
    await expect(items.first()).toHaveAttribute('data-ts', '284600')
    await expect(items.first()).toContainText('Counter visit')
    await page.getByTestId('activity-show-all').click()
    await expect(items).toHaveCount(13) // 2 entries + 11 counter visits; exits and lost tracks are Details only
    // Technical detail stays in Details: no run id, camera code, track ids, exits or raw units on the page.
    const main = await page.locator('main').innerText()
    for (const t of [D, 'G421', 'person-seconds', 'pipeline', 'BoT-SORT']) expect(main).not.toContain(t)
    for (const re of [/\btrack\b/i, /\bexits?\b/i, /\bID\b/]) expect(main).not.toMatch(re)
    await page.getByTestId('details-button').click()
    const details = page.getByTestId('details-panel')
    await expect(details.getByTestId('details-note-heatmap')).toContainText('person-seconds')
    await expect(details.getByTestId('details-note-heatmap')).toContainText('equals the independent sum')
    await expect(details.getByTestId('details-note-visitors')).toContainText('known false exit')
    await expect(details.getByTestId('details-note-visitors')).toContainText('was missed')
    await expect(details.getByTestId('details-note-visitors')).toContainText('not an exit')
    // The older renders are only here, with their counter warning.
    const rec = details.getByTestId('details-recordings')
    await expect(rec.locator('[data-file="full_main_D_selected.mp4"]').getByTestId('conflict-warning')).toBeVisible()
    await expect(rec.locator('[data-file="rym_cafe_G421_D_172-230s_boxes.mp4"]')).toContainText('default')
    await page.keyboard.press('Escape')
    await page.screenshot({ path: `${SHOTS}/6d_manager_full_period.png`, fullPage: true })
    expect(errors).toEqual([])
  })

  test('figures and map follow the playhead, also backwards: 02:50, 04:35, 00:00', async ({ page, request }) => {
    for (const [t, entries, counter] of [[170000, 0, 7], [275000, 2, 10]] as const) {
      await page.goto(`/?source=api&run=${D}&camera=G421&t=${t}&n=${t}#/manager`)
      await expect(page.getByTestId('manager-scope')).toHaveAttribute('data-mode', 'replay', { timeout: 10_000 })
      await expect(page.getByTestId('scope-text')).toHaveText(`Café · Recorded · 5 min · Activity through ${clock(t)}`)
      expect(await visitorsAt(request, t)).toMatchObject({ entries, cashier_visit_events: counter })
      await expect.poll(() => figures(page)).toEqual([String(entries), String(counter)])
      await expectMapMatchesApi(page, request, t)
    }
    // Backward seek on the shared timeline from 04:35 to 02:50 (Home, then forward to 170 s).
    const slider = page.getByRole('slider', { name: 'Replay position' })
    await slider.focus()
    await page.keyboard.press('Home')
    for (let i = 0; i < 170; i += 1) await page.keyboard.press('ArrowRight')
    await expect(slider).toHaveAttribute('aria-valuenow', '170000')
    await expect(page.getByTestId('sync-status')).toHaveAttribute('data-as-of', '170000', { timeout: 10_000 })
    await expect.poll(() => figures(page)).toEqual(['0', '7'])
    await expectMapMatchesApi(page, request, 170000)
    // At 00:00 the figures are a real zero, not missing data.
    await slider.focus() // the map check above switched views with the mouse
    await page.keyboard.press('Home')
    await expect(page.getByTestId('sync-status')).toHaveAttribute('data-as-of', '0', { timeout: 10_000 })
    await expect.poll(() => figures(page)).toEqual(['0', '0'])
    await expect(page.getByTestId('activity-empty')).toContainText('No entries or counter visits yet by 00:00')
  })

  test('cards and map labels select an area and filter the activity; keyboard works', async ({ page }) => {
    await page.goto(`/?source=api&run=${D}&camera=G421#/manager`)
    await expect.poll(() => figures(page)).toEqual(['2', '11'])
    const entries = page.getByTestId('kpi-entries')
    await entries.focus()
    await page.keyboard.press('Enter')
    await expect(entries).toHaveAttribute('aria-pressed', 'true')
    await expect(page.getByTestId('map-entrance')).toHaveAttribute('data-focus', 'true')
    await expect(page.getByTestId('map-label-entrance')).toHaveAttribute('aria-pressed', 'true')
    const items = page.getByTestId('activity-list').locator('li')
    await expect(items).toHaveCount(2)
    await expect(items.nth(0)).toContainText('Entry at right door')
    await expect(items.nth(0)).toHaveAttribute('data-ts', '210700')
    // The matching map label switches to counter visits.
    const counter = page.getByTestId('map-label-counter')
    await counter.focus()
    await page.keyboard.press('Space')
    await expect(page.getByTestId('kpi-counter')).toHaveAttribute('aria-pressed', 'true')
    await expect(page.getByTestId('map-counter')).toHaveAttribute('data-focus', 'true')
    await expect(items.first()).toContainText('Counter visit')
    await page.getByTestId('activity-show-all').click()
    await expect(items).toHaveCount(11)
    await page.getByRole('button', { name: 'Clear filter' }).click()
    await expect(items).toHaveCount(13)
  })

  test('Time spent, Visits by area and Camera views keep the playhead and session', async ({ page }) => {
    await openAt(page, 182000, 'manager', undefined, D, 'G421')
    const url = new URL(page.url())
    await page.getByRole('radio', { name: 'Camera' }).click()
    await expect(page.getByTestId('cafe-map')).toHaveAttribute('data-layer', 'camera')
    const cam = page.getByTestId('map-camera')
    await expect(cam).toHaveAttribute('data-offset', '172000')
    await expect.poll(() => cam.evaluate((v: HTMLVideoElement) => Math.round(v.currentTime * 10) / 10), { timeout: 15_000 }).toBe(10)
    await expect(page.getByRole('slider', { name: 'Replay position' })).toHaveAttribute('aria-valuenow', '182000')
    expect(new URL(page.url()).searchParams.get('layer')).toBe('camera')
    for (const k of ['run', 'camera', 'source']) expect(new URL(page.url()).searchParams.get(k)).toBe(url.searchParams.get(k))
    await page.screenshot({ path: `${SHOTS}/6d_manager_camera_182s.png` })
    // Outside the clip the camera layer says so and offers to go there.
    await page.getByRole('radio', { name: 'Time spent' }).click()
    await expect(page.getByRole('slider', { name: 'Replay position' })).toHaveAttribute('aria-valuenow', '182000')
    await expect(page.getByTestId('heat-cells')).toBeVisible()
    await expect(page.getByTestId('map-counter')).toBeVisible()
    expect(new URL(page.url()).searchParams.get('layer')).toBeNull() // the default view needs no parameter
    await page.getByRole('radio', { name: 'Visits by area' }).click()
    await expect(page.getByTestId('cafe-map')).toHaveAttribute('data-layer', 'traffic')
    await expect(page.getByTestId('heat-cells')).toHaveCount(0)
    await expect(page.getByTestId('traffic-areas')).toBeVisible()
    await expect(page.getByTestId('cafe-layout')).toBeVisible()
    await expect(page.getByRole('slider', { name: 'Replay position' })).toHaveAttribute('aria-valuenow', '182000')
    expect(new URL(page.url()).searchParams.get('layer')).toBe('traffic')
    await openAt(page, 60000, 'manager', undefined, D, 'G421')
    await page.getByRole('radio', { name: 'Camera' }).click()
    await expect(page.getByTestId('camera-unavailable')).toContainText('covers 02:52–03:50 only')
  })

  test('Watch opens the box clip in Replay at the event time (offset applied once)', async ({ page, request }) => {
    await page.goto(`/?source=api&run=${D}&camera=G421#/manager`)
    await expect.poll(() => figures(page)).toEqual(['2', '11'])
    await page.getByTestId('kpi-entries').click()
    const first = page.getByTestId('activity-list').locator('li[data-ts="177000"]')
    await first.getByRole('button', { name: 'Watch at 02:57' }).click()
    await expect(page).toHaveURL(/#\/replay/)
    await expect(page.getByTestId('footage')).toHaveAttribute('data-check', 'ok', { timeout: 20_000 })
    await expect(page.getByTestId('footage')).toHaveAttribute('data-offset', '172000')
    await expect.poll(() => page.locator('video').evaluate((v: HTMLVideoElement) => Math.round(v.currentTime * 10) / 10)).toBe(5)
    await expect(page.getByTestId('door-live')).toHaveAttribute('data-entries', '1', { timeout: 10_000 })
    expect((await visitorsAt(request, 177000)).entries).toBe(1)
    // Events without footage say so instead of offering a button.
    await page.goto(`/?source=api&run=${D}&camera=G421&n=w#/manager`)
    await expect(page.getByTestId('activity-list').locator('li[data-ts="284600"]')).toContainText('No video')
  })

  test('Replay defaults to the box-only clip inside its window and the map outside it', async ({ page }) => {
    await openAt(page, 182000, 'replay', undefined, D, 'G421')
    await expect(page.getByTestId('footage')).toHaveAttribute('data-check', 'ok', { timeout: 20_000 })
    await expect(page.getByTestId('footage')).toHaveAttribute('data-offset', '172000')
    await expect(page.getByTestId('overlay-note')).not.toContainText('Burned-in counters')
    await expect(page.getByRole('button', { name: 'Play the recording' })).toHaveCount(0)
    await expect(page.getByTestId('door-live')).toHaveAttribute('data-entries', '1', { timeout: 10_000 })
    await page.screenshot({ path: `${SHOTS}/6d_replay_box_clip_182s.png` })
    await openAt(page, 60000, 'replay', undefined, D, 'G421')
    await expect(page.getByTestId('footage')).toHaveCount(0)
    await expect(page.getByTestId('cafe-map')).toBeVisible()
    await expect(page.getByTestId('scope-text')).toHaveText('Café · Recorded · 5 min · Activity through 01:00')
    // Exits never appear on the scrubber or the activity list.
    await expect(page.getByText('Exit', { exact: true })).toHaveCount(0)
    // The old full render opens from Details only, with its warning kept.
    await page.getByTestId('details-button').click()
    await page.getByTestId('details-recordings').locator('[data-file="full_main_D_selected.mp4"]').getByRole('button', { name: 'Open in Replay' }).click()
    await page.keyboard.press('Escape')
    await expect(page.getByTestId('footage')).toHaveAttribute('data-offset', '0', { timeout: 20_000 })
    await expect(page.getByTestId('overlay-note')).toContainText('Burned-in counters')
  })

  test('map, layout and heat stay aligned on phone and laptop', async ({ browser }) => {
    for (const [w, hgt] of [[390, 844], [1366, 768], [1920, 1080]] as const) {
      const ctx = await browser.newContext({ viewport: { width: w, height: hgt } })
      const page = await ctx.newPage()
      await page.goto(`/?source=api&run=${D}&camera=G421#/manager`)
      await expect(page.getByTestId('heat-cells')).toBeVisible({ timeout: 15_000 })
      const frame = (await page.getByTestId('map-frame').boundingBox())!
      // Inner box (inside the 1 px border): the SVG, heat grid and labels share it exactly.
      const inner = await page.getByTestId('map-frame').evaluate((el) => ({ w: el.clientWidth, h: el.clientHeight }))
      const svg = (await page.getByTestId('map-frame').locator('svg[role="img"]').boundingBox())!
      expect(Math.abs(inner.w / inner.h - 1920 / 1072)).toBeLessThan(0.01)
      expect(Math.abs(svg.width - inner.w) + Math.abs(svg.height - inner.h)).toBeLessThan(1)
      for (const id of ['entrance', 'counter']) {
        const b = (await page.getByTestId(`map-label-${id}`).boundingBox())!
        expect(b.x).toBeGreaterThanOrEqual(frame.x - 1)
        expect(b.x + b.width).toBeLessThanOrEqual(frame.x + frame.width + 1)
      }
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
      await page.screenshot({ path: `${SHOTS}/6d_manager_${w}.png`, fullPage: true })
      await ctx.close()
    }
  })

  test('cameras without matching geometry never get the café layout', async ({ page }) => {
    // G420 (separate entrance, empty export): an explicit empty state, never zeros, never the café drawing.
    await page.goto(`/?source=api&run=ve3_g420_entr_final_0_60#/manager`)
    await expect(page.getByTestId('data-empty')).toContainText('This run has no events', { timeout: 10_000 })
    await expect(page.getByTestId('kpi-entries')).toHaveCount(0)
    await expect(page.getByTestId('cafe-layout')).toHaveCount(0)
    // The calibration run shares G421's reviewed geometry, so it may use the layout.
    await page.goto(`/?source=api&run=ve3_g421_cal_final_full&camera=G421&n=c#/manager`)
    await expect(page.getByTestId('cafe-layout')).toBeVisible({ timeout: 15_000 })
    // Hall keeps its table metrics and staff workflow.
    await page.goto(`/?source=api&run=demo1&camera=hall&n=h#/manager`)
    // Stage 8B.1: the camera-confirmation figure is shown only with camera verification on (off by default).
    await expect(page.getByTestId('kpi-unresolved')).toBeVisible({ timeout: 10_000 })
    await expect(page.getByTestId('workflow-panel')).toBeVisible()
    await expect(page.getByTestId('kpi-alert-to-resolution')).toHaveCount(0)
    await expect(page.getByTestId('cafe-map')).toHaveCount(0)
    await expect(page.getByTestId('scope-text')).toHaveText('Hall demo · Illustrative · 2 min · Full period')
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
    // The verified box-only clip opens by default when the playhead is inside its window.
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
    await expect(page.getByTestId('overlay-note')).toContainText('Boxes mark people the tracker followed')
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
        // The verified clip opens by default at 03:02; detach it to try another file.
        await expect(page.getByTestId('footage')).toHaveAttribute('data-check', 'ok', { timeout: 20_000 })
        await page.getByRole('button', { name: 'Detach' }).click()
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
