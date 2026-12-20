/**
 * Stage 7 LIVE suite: real Vite -> FastAPI (5B.2 routes + migration 0003) -> PostgreSQL, two
 * independent browser contexts. Nothing is intercepted except the explicit failure tests.
 *
 *  - demo1 / T04 (Otabek's real sample): claim 80 s, "Mark as cleaned" 85 s, review at 115 s
 *    (grace 30 s), camera verification 119 s, rewind, reload, Manager figures.
 *  - syn_s7_workflow (SYNTHETIC fixture, tests/fixtures/stage7): camera dropout after the
 *    alert (verification unavailable) and camera confirmation before staff completion.
 *  - Café D (real Stage 4C export): the counter count is on the map and equals the API, Visits
 *    by area matches the API, Time spent (the default since 8D) marks the counter as partly out of view.
 *
 * Stage 8B.1: camera verification after a completion is now behind
 * DELEVER_VISITORS_ENABLE_CAMERA_VERIFICATION (off by default), so run this suite against an
 * API started with that switch on. The MVP default is covered by stage8b1.spec.ts.
 */
import { expect, test, type APIRequestContext, type Browser, type BrowserContext, type Page } from '@playwright/test'

const HALL = 'demo1'
const SYN = 'syn_s7_workflow'
const D = 's4c_main_D_botsort_R'
const INC = 'inc_T04_76000_d086020f'
const SHOTS = process.env.LIVE_SHOTS ?? 'screenshots/stage7/live'

type Json = Record<string, any> // eslint-disable-line @typescript-eslint/no-explicit-any

async function api(request: APIRequestContext, route: string): Promise<Json> {
  const res = await request.get(route)
  expect(res.status(), `${route} -> HTTP ${res.status()}`).toBe(200)
  return (await res.json()) as Json
}

async function newClient(browser: Browser, actor: string, viewport = { width: 1366, height: 768 }): Promise<{ ctx: BrowserContext; page: Page; errors: string[] }> {
  const ctx = await browser.newContext({ viewport })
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
  await page.goto(`/?source=api&run=${run}&camera=${camera}${s}&t=${t}&autoplay=0&n=${nonce}#/${view}`)
  await expect(page.getByTestId('sync-status')).toHaveAttribute('data-as-of', String(t), { timeout: 10_000 })
  if (session && view !== 'manager') await expect(page.getByTestId('shared-session').first()).toHaveAttribute('data-session', session, { timeout: 10_000 })
}

async function startSession(page: Page): Promise<string> {
  await page.getByRole('button', { name: /Start shared session|New clean session/ }).first().click()
  const bar = page.getByTestId('shared-session').first()
  await expect(bar).toHaveAttribute('data-session', /^rs_/, { timeout: 10_000 })
  return (await bar.getAttribute('data-session')) as string
}

const task = (page: Page, table: string) => page.getByTestId(`task-${table}`)
async function expand(page: Page, table: string) {
  const card = task(page, table)
  if ((await card.getByTestId('workflow-steps').count()) === 0) await card.getByRole('button', { name: new RegExp(`Table ${table.slice(1)}`) }).click()
  await expect(card.getByTestId('workflow-steps')).toBeVisible()
}

async function incidentState(request: APIRequestContext, session: string, asOf: number, run = HALL, inc = INC): Promise<Json> {
  return api(request, `/api/v1/runs/${run}/incidents/${inc}/actions?session_id=${session}&camera_id=hall&as_of_ms=${asOf}`)
}

async function board(request: APIRequestContext, session: string, asOf: number, run = HALL): Promise<Json> {
  return api(request, `/api/v1/runs/${run}/replay-sessions/${session}/incidents?as_of_ms=${asOf}&camera_id=hall`)
}

async function quiet(page: Page) {
  await page.mouse.move(5, 5)
  await page.waitForTimeout(300)
}

test.describe.configure({ mode: 'serial' })

test('complete T04 workflow in the 40/60 Replay and on Staff, two browsers', async ({ browser, request }) => {
  const a = await newClient(browser, 'staff-alpha')
  const b = await newClient(browser, 'staff-bravo')

  await openAt(a.page, 80000, 'replay')
  const session = await startSession(a.page)
  await openAt(a.page, 80000, 'replay', session)
  await expect(task(a.page, 'T04')).toHaveAttribute('data-status', 'open')
  await task(a.page, 'T04').getByRole('button', { name: 'I’ll take it' }).click()
  await expect(task(a.page, 'T04')).toHaveAttribute('data-status', 'acknowledged')
  await expect(task(a.page, 'T04').getByTestId('mark-cleaned')).toBeEnabled()
  await quiet(a.page)
  await a.page.screenshot({ path: `${SHOTS}/01_replay_assigned_80s_alpha.png` })

  // B (another employee) sees the assignment and cannot complete someone else's task.
  await openAt(b.page, 82000, 'staff', session)
  await expect(task(b.page, 'T04')).toHaveAttribute('data-status', 'acknowledged')
  await expect(task(b.page, 'T04').getByTestId('mark-cleaned')).toBeDisabled()
  await expect(task(b.page, 'T04').getByTestId('mark-cleaned-note')).toContainText('Assigned to staff-alpha')

  // A marks it cleaned at 85 s; a double click stores one completion.
  await openAt(a.page, 85000, 'replay', session)
  const posts: string[] = []
  a.page.on('request', (r) => r.method() === 'POST' && r.url().includes('/actions') && posts.push(r.postData() ?? ''))
  await task(a.page, 'T04').getByTestId('mark-cleaned').dblclick()
  await expect(a.page.getByTestId('action-notice')).toContainText('marked cleaned by staff-alpha')
  await expect(task(a.page, 'T04')).toHaveAttribute('data-status', 'awaiting_verification')
  await expect(task(a.page, 'T04').getByTestId('verification-note')).toHaveAttribute('data-verification', 'pending')
  expect(posts.filter((p) => p.includes('staff_completed'))).toHaveLength(1)
  const b85 = await board(request, session, 85000)
  expect(b85.active_assignments).toEqual([])
  expect(b85.incidents[0]).toMatchObject({ staff_status: 'staff_completed', assignment_active: false, completion: { actor_id: 'staff-alpha', completed_at_ms: 85000, verification_due_at_ms: 115000 } })
  await quiet(a.page)
  await a.page.screenshot({ path: `${SHOTS}/02_replay_marked_cleaned_85s_alpha.png` })

  // B at 100 s: completed, waiting for the camera; steps show both sources.
  await openAt(b.page, 100000, 'staff', session)
  await expect(task(b.page, 'T04')).toHaveAttribute('data-status', 'awaiting_verification')
  await expand(b.page, 'T04')
  const steps = task(b.page, 'T04').getByTestId('workflow-steps')
  await expect(steps.locator('[data-step="completed"]')).toHaveAttribute('data-state', 'done')
  await expect(steps.locator('[data-step="verified"]')).toHaveAttribute('data-state', 'current')
  await expect(steps.locator('[data-step="occupied"]')).toContainText('00:02')
  await expect(steps.locator('[data-step="dirty"]')).toContainText('00:31')

  // 115 s: the camera still reports dirty after the 30 s grace period -> review.
  await openAt(b.page, 115000, 'staff', session)
  await expect(task(b.page, 'T04')).toHaveAttribute('data-status', 'verify_review')
  await expect(task(b.page, 'T04').getByTestId('task-label')).toContainText('Needs review · camera still sees it uncleared')
  expect((await incidentState(request, session, 115000)).staff_status).toBe('verification_review')
  await quiet(b.page)
  await b.page.screenshot({ path: `${SHOTS}/03_staff_review_115s_bravo.png` })

  // 119 s: camera verified; the review is closed but its time is kept.
  await openAt(a.page, 119000, 'replay', session)
  await expect(task(a.page, 'T04')).toHaveCount(0)
  await a.page.getByRole('tab', { name: /History/ }).click()
  await expand(a.page, 'T04')
  await expect(task(a.page, 'T04').locator('[data-step="verified"]')).toContainText('after the grace period')
  const st119 = await incidentState(request, session, 119000)
  expect(st119.verification).toMatchObject({ status: 'verified', review_since_ms: 115000, completion_to_verification_ms: 34000 })
  await quiet(a.page)
  await a.page.screenshot({ path: `${SHOTS}/04_replay_camera_verified_119s_alpha.png` })

  // Rewind to 84 s: assigned again, the completion hidden (not deleted); reload keeps the session.
  await openAt(b.page, 84000, 'staff', session)
  await expect(task(b.page, 'T04')).toHaveAttribute('data-status', 'acknowledged')
  expect((await incidentState(request, session, 84000)).hidden_later_actions).toBe(1)
  await b.page.reload()
  await expect(b.page.getByTestId('shared-session').first()).toHaveAttribute('data-session', session, { timeout: 10_000 })
  // Reopen without ?session=: this browser restores its session and sees the stored completion.
  await openAt(b.page, 100000, 'staff')
  await expect(b.page.getByTestId('shared-session').first()).toHaveAttribute('data-session', session, { timeout: 10_000 })
  await expect(task(b.page, 'T04')).toHaveAttribute('data-status', 'awaiting_verification', { timeout: 10_000 })

  // Manager in the same session at 119 s.
  await openAt(b.page, 119000, 'manager', session)
  const wf = b.page.getByTestId('workflow-panel')
  await expect(wf.getByTestId('wf-alert-to-claim')).toContainText('4s')
  await expect(wf.getByTestId('wf-assign-to-complete')).toContainText('5s')
  await expect(wf.getByTestId('wf-dirty-to-ready')).toContainText('1m 28s')
  await expect(wf.getByTestId('wf-verified-after-staff')).toHaveText('1')
  await expect(wf.getByTestId('wf-manual-only')).toHaveText('0')
  await expect(wf.getByTestId('wf-outstanding')).toContainText('0')
  await expect(wf).toContainText('not hands-on cleaning time')
  await quiet(b.page)
  await b.page.screenshot({ path: `${SHOTS}/05_manager_workflow_119s.png`, fullPage: true })

  const history = (await incidentState(request, session, 200000)).history as Json[]
  expect(history.map((h) => h.action_type)).toEqual(['acknowledge', 'staff_completed'])
  for (const c of [a, b]) expect(c.errors).toEqual([])
  await a.ctx.close()
  await b.ctx.close()
})

test('two browsers press Mark as cleaned at once: one completion, the other is told', async ({ browser, request }) => {
  const a = await newClient(browser, 'staff-alpha')
  const b = await newClient(browser, 'staff-alpha') // same employee on two devices
  await openAt(a.page, 80000, 'staff')
  const session = await startSession(a.page)
  await openAt(a.page, 80000, 'staff', session)
  await task(a.page, 'T04').getByRole('button', { name: 'I’ll take it' }).click()
  await expect(task(a.page, 'T04')).toHaveAttribute('data-status', 'acknowledged')
  await openAt(a.page, 90000, 'staff', session)
  await openAt(b.page, 90000, 'staff', session)
  await Promise.all([task(a.page, 'T04').getByTestId('mark-cleaned').click(), task(b.page, 'T04').getByTestId('mark-cleaned').click()])
  const st = await incidentState(request, session, 90000)
  expect(st.history.filter((h: Json) => h.action_type === 'staff_completed')).toHaveLength(1)
  for (const c of [a, b]) await expect(task(c.page, 'T04')).toHaveAttribute('data-status', 'awaiting_verification', { timeout: 10_000 })
  const texts = [await a.page.getByTestId('action-notice').count(), await b.page.getByTestId('action-error').count(), await a.page.getByTestId('action-error').count(), await b.page.getByTestId('action-notice').count()]
  expect(texts.reduce((x, y) => x + y, 0)).toBeGreaterThanOrEqual(1)
  for (const c of [a, b]) expect(c.errors.filter((e) => !e.includes('409'))).toEqual([])
  await a.ctx.close()
  await b.ctx.close()
})

test('a lost Mark as cleaned is retried with the same key and stored once', async ({ browser, request }) => {
  const a = await newClient(browser, 'staff-alpha')
  await openAt(a.page, 80000, 'staff')
  const session = await startSession(a.page)
  await openAt(a.page, 80000, 'staff', session)
  await task(a.page, 'T04').getByRole('button', { name: 'I’ll take it' }).click()
  await expect(task(a.page, 'T04')).toHaveAttribute('data-status', 'acknowledged')
  await openAt(a.page, 88000, 'staff', session)
  const keys: string[] = []
  await a.page.route('**/incidents/*/actions', async (route) => {
    if (route.request().method() !== 'POST') return route.continue()
    keys.push(JSON.parse(route.request().postData() ?? '{}').idempotency_key)
    await route.abort('connectionreset')
  })
  await task(a.page, 'T04').getByTestId('mark-cleaned').click()
  await expect(a.page.getByTestId('action-error')).toContainText('Not confirmed')
  await expect(task(a.page, 'T04')).toHaveAttribute('data-status', 'acknowledged') // never a local success
  await a.page.unroute('**/incidents/*/actions')
  const posted: string[] = []
  a.page.on('request', (r) => r.method() === 'POST' && r.url().includes('/actions') && posted.push(JSON.parse(r.postData() ?? '{}').idempotency_key))
  await a.page.getByRole('button', { name: 'Retry same action' }).click()
  await expect(task(a.page, 'T04')).toHaveAttribute('data-status', 'awaiting_verification', { timeout: 10_000 })
  expect(posted).toEqual([keys[0]])
  const st = await incidentState(request, session, 90000)
  expect(st.history.map((h: Json) => h.action_type)).toEqual(['acknowledge', 'staff_completed'])
  await a.ctx.close()
})

test('camera resolution that wins the race is explained, not shown as a failure', async ({ browser, request }) => {
  const a = await newClient(browser, 'staff-alpha')
  await openAt(a.page, 80000, 'staff')
  const session = await startSession(a.page)
  await openAt(a.page, 80000, 'staff', session)
  await task(a.page, 'T04').getByRole('button', { name: 'I’ll take it' }).click()
  await expect(task(a.page, 'T04')).toHaveAttribute('data-status', 'acknowledged')
  await openAt(a.page, 118000, 'staff', session)
  // The press reaches the server after the camera resolution (simulated by moving its replay time).
  await a.page.route('**/incidents/*/actions', async (route) => {
    if (route.request().method() !== 'POST') return route.continue()
    const body = JSON.parse(route.request().postData() ?? '{}')
    await route.continue({ postData: JSON.stringify({ ...body, recording_ts_ms: 119500 }) })
  })
  await task(a.page, 'T04').getByTestId('mark-cleaned').click()
  await expect(a.page.getByTestId('action-error')).toContainText('camera already confirmed this table clear at 01:59')
  await a.page.unroute('**/incidents/*/actions')
  expect((await incidentState(request, session, 120000)).history).toHaveLength(1)
  await a.ctx.close()
})

test('synthetic coverage cases: dropout keeps the manual completion; a non-sustained closing is not a confirmation', async ({ browser, request }) => {
  const a = await newClient(browser, 'staff-alpha')
  await openAt(a.page, 60000, 'staff', undefined, SYN)
  await expect(a.page.getByText(/Synthetic/).first()).toBeVisible()
  const session = await startSession(a.page)
  await openAt(a.page, 60000, 'staff', session, SYN)
  for (const t of ['T21', 'T23']) {
    await expand(a.page, t)
    await task(a.page, t).getByRole('button', { name: 'I’ll take it' }).click()
    await expect(task(a.page, t)).toHaveAttribute('data-status', 'acknowledged')
  }
  await openAt(a.page, 80000, 'staff', session, SYN)
  for (const t of ['T21', 'T23']) {
    await expand(a.page, t)
    await task(a.page, t).getByTestId('mark-cleaned').click()
    await expect(task(a.page, t)).toHaveAttribute('data-status', /awaiting_verification|verify_review/)
  }
  await openAt(a.page, 170000, 'staff', session, SYN)
  await expand(a.page, 'T21')
  await expect(task(a.page, 'T21')).toHaveAttribute('data-status', 'awaiting_verification')
  await expect(task(a.page, 'T21').getByTestId('verification-note')).toContainText('Verification unavailable')
  await expect(task(a.page, 'T23')).toHaveAttribute('data-status', 'verify_review')
  await quiet(a.page)
  await a.page.screenshot({ path: `${SHOTS}/06_synthetic_unavailable_and_review_170s.png` })
  const b = await board(request, session, 170000, SYN)
  const by = Object.fromEntries((b.incidents as Json[]).map((r) => [r.incident.table_id, r]))
  expect(by.T21.verification.status).toBe('unavailable')
  // Stage 8B: the synthetic T22 closes with reason synthetic_clear_verified, not the producer's
  // sustained_clear_verified, so it ends without a camera confirmation and needs review.
  expect(by.T22.verification.status).toBe('not_confirmed')
  expect(by.T22.staff_status).toBe('unconfirmed')
  expect(by.T23.verification.status).toBe('review_required')
  expect(b.workflow).toMatchObject({
    requiring_review: 2,
    unconfirmed: 1,
    verification_unavailable: 1,
    completions: { staff_completed: 2, camera_only: 0, staff_only_unverified: 2 },
  })
  // T22 ended at 90 s: no Mark as cleaned is offered, and it is not shown as cleared.
  await a.page.getByRole('tab', { name: /History/ }).click()
  await expand(a.page, 'T22')
  await expect(task(a.page, 'T22')).toHaveAttribute('data-status', 'unconfirmed')
  await expect(task(a.page, 'T22').getByTestId('mark-cleaned')).toHaveCount(0)
  await expect(task(a.page, 'T22').locator('[data-step="completed"]')).toContainText('the request ended')
  await a.page.goto(`/?source=api&run=${SYN}&camera=hall&session=${session}&t=170000&autoplay=0#/manager`)
  await expect(a.page.getByTestId('wf-review')).toContainText('1 closed without camera confirmation')
  await expect(a.page.getByTestId('wf-review')).toContainText('1 cannot be verified by camera')
  await quiet(a.page)
  await a.page.screenshot({ path: `${SHOTS}/07_synthetic_manager_170s.png`, fullPage: true })
  expect(a.errors).toEqual([])
  await a.ctx.close()
})

test('an API without completion support shows the button as unavailable, never a local success', async ({ browser }) => {
  const a = await newClient(browser, 'staff-alpha')
  await a.page.route('**/replay-sessions/*/incidents?*', async (route) => {
    const res = await route.fetch()
    const body = await res.json()
    delete body.workflow
    delete body.active_assignments
    await route.fulfill({ response: res, json: body })
  })
  await openAt(a.page, 80000, 'staff')
  const session = await startSession(a.page)
  await openAt(a.page, 80000, 'staff', session)
  await task(a.page, 'T04').getByRole('button', { name: 'I’ll take it' }).click()
  await expect(task(a.page, 'T04')).toHaveAttribute('data-status', 'acknowledged')
  await expect(task(a.page, 'T04').getByTestId('mark-cleaned')).toBeDisabled()
  await expect(task(a.page, 'T04').getByTestId('mark-cleaned-note')).toContainText('cannot store completions')
  await a.ctx.close()
})

test('Staff Mark as cleaned on a phone', async ({ browser }) => {
  const a = await newClient(browser, 'staff-alpha', { width: 390, height: 844 })
  await openAt(a.page, 80000, 'staff')
  const session = await startSession(a.page)
  await openAt(a.page, 80000, 'staff', session)
  await task(a.page, 'T04').getByRole('button', { name: 'I’ll take it' }).click()
  const button = task(a.page, 'T04').getByTestId('mark-cleaned')
  await button.scrollIntoViewIfNeeded()
  const box = await button.boundingBox()
  expect(box!.height).toBeGreaterThanOrEqual(48) // large touch target
  expect(box!.width).toBeGreaterThan(390 * 0.7) // full card width on a 390 px phone
  await a.page.screenshot({ path: `${SHOTS}/08_phone_mark_cleaned_80s.png`, fullPage: true })
  await button.click()
  await expect(task(a.page, 'T04')).toHaveAttribute('data-status', 'awaiting_verification')
  await a.ctx.close()
})

test.describe('café D heatmap redesign', () => {
  async function journeys(request: APIRequestContext, asOf?: number): Promise<Json> {
    return api(request, `/api/v1/runs/${D}/analytics/journeys?camera_id=G421${asOf === undefined ? '' : `&as_of_ms=${asOf}`}`)
  }

  test('Visits by area: the counter count on the map equals the API', async ({ page, request }) => {
    await page.goto(`/?source=api&run=${D}&camera=G421&layer=traffic#/manager`)
    const map = page.getByTestId('cafe-map')
    await expect(map).toHaveAttribute('data-layer', 'traffic')
    const j = await journeys(request)
    const counter = (j.zones as Json[]).find((z) => z.zone_id === 'counter')!
    await expect(page.getByTestId('map-counter-visits')).toHaveText('11')
    expect(counter.qualified_stays).toBe(11) // whole recording: stays and events agree
    for (const z of j.zones as Json[]) {
      if (z.zone_id === 'queue') continue
      await expect(page.getByTestId(`zone-row-${z.zone_id}`)).toHaveAttribute('data-visits', String(z.qualified_stays))
    }
    await expect(page.getByTestId('zone-row-queue')).toHaveCount(0)
    await expect(page.getByTestId('traffic-headline')).not.toContainText(/customer|people/i)
    await page.getByTestId('map-label-tables').click()
    await expect(page.getByTestId('zone-detail')).toContainText('not unique customers')
    await quiet(page)
    await page.screenshot({ path: `${SHOTS}/10_manager_D_traffic_full.png`, fullPage: true })
  })

  test('Time spent keeps the API mass, masks the counter and marks it partly out of view', async ({ page, request }) => {
    await page.goto(`/?source=api&run=${D}&camera=G421&layer=time#/manager`)
    const field = page.getByTestId('heat-cells')
    await expect(field).toBeVisible()
    const heat = await api(request, `/api/v1/runs/${D}/analytics/heatmap?camera_id=G421`)
    await expect(field).toHaveAttribute('data-total', String(heat.total_person_seconds))
    expect(Number(await field.getAttribute('data-masked'))).toBeGreaterThan(0)
    await expect(page.getByTestId('partial-coverage')).toHaveCount(1)
    await expect(page.getByTestId('zone-row-counter')).toHaveAttribute('data-coverage', 'partial')
    await expect(page.getByTestId('zone-row-tables')).toHaveAttribute('data-coverage', 'full')
    await expect(page.getByTestId('map-counter-visits')).toHaveText('11')
    await expect(page.getByTestId('partial-coverage-legend')).toHaveText('Partly out of view')
    await page.getByTestId('zone-row-counter').click()
    await expect(page.getByTestId('zone-detail')).toContainText('cuts people off at the frame edge')
    await quiet(page)
    await page.screenshot({ path: `${SHOTS}/11_manager_D_time_counter_selected.png`, fullPage: true })
  })

  test('counter visits follow the replay timeline: 7 at 02:50, 10 at 04:35, 11 overall; also backwards', async ({ page, request }) => {
    for (const [t, expected] of [
      [170000, 7],
      [275000, 10],
      [60000, 3],
    ] as const) {
      await page.goto(`/?source=api&run=${D}&camera=G421&t=${t}&autoplay=0#/manager`)
      const cam = (await api(request, `/api/v1/runs/${D}/analytics/visitors?as_of_ms=${t}&camera_id=G421`)).cameras[0] as Json
      expect(cam.cashier_visit_events).toBe(expected)
      await expect(page.getByTestId('map-counter-visits')).toHaveText(String(expected), { timeout: 10_000 })
      await expect(page.getByTestId('kpi-counter')).toHaveAttribute('data-value', String(expected))
      await expect(page.getByTestId('zone-row-counter')).toHaveAttribute('data-visits', String(expected))
    }
    await page.goto(`/?source=api&run=${D}&camera=G421#/manager`)
    await expect(page.getByTestId('map-counter-visits')).toHaveText('11', { timeout: 10_000 })
    // Replay (compact map) at 02:50 outside the clip window shows the same figure as its card.
    await page.goto(`/?source=api&run=${D}&camera=G421&t=170000&autoplay=0#/replay`)
    await expect(page.getByTestId('door-live')).toHaveAttribute('data-counter', '7', { timeout: 10_000 })
    await expect(page.getByTestId('map-counter-visits')).toHaveText('7')
    await page.goto(`/?source=api&run=${D}&camera=G421&layer=heatmap#/manager`)
    await expect(page.getByTestId('cafe-map')).toHaveAttribute('data-layer', 'time')
    await page.getByTestId('layer-traffic').click()
    expect(new URL(page.url()).searchParams.get('layer')).toBe('traffic')
    await page.getByTestId('layer-time').click()
    expect(new URL(page.url()).searchParams.get('layer')).toBeNull()
  })

  test('laptop and phone layouts keep labels inside the frame', async ({ browser }) => {
    for (const [w, h] of [
      [1366, 768],
      [1920, 1080],
      [390, 844],
    ] as const) {
      const ctx = await browser.newContext({ viewport: { width: w, height: h } })
      const page = await ctx.newPage()
      for (const layer of ['traffic', 'time']) {
        await page.goto(`/?source=api&run=${D}&camera=G421&layer=${layer}#/manager`)
        await expect(page.getByTestId('map-counter-visits')).toHaveText('11', { timeout: 10_000 })
        const frame = (await page.getByTestId('map-frame').boundingBox())!
        for (const id of ['map-label-counter', 'map-label-entrance', 'map-label-tables', 'map-label-lounge', 'map-label-coffee']) {
          const b = (await page.getByTestId(id).boundingBox())!
          expect(b.x, `${id} at ${w}`).toBeGreaterThanOrEqual(frame.x - 1)
          expect(b.x + b.width, `${id} at ${w}`).toBeLessThanOrEqual(frame.x + frame.width + 1)
        }
        await page.getByTestId('cafe-map').screenshot({ path: `${SHOTS}/12_map_${layer}_${w}.png` })
      }
      await ctx.close()
    }
  })
})
