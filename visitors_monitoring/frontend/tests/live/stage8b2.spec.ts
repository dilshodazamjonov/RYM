/**
 * Stage 8B.2 LIVE suite: the interactive cleaning demo in Staff, against a real (disposable) API.
 * Real Vite -> FastAPI -> PostgreSQL, independent browser contexts. Nothing is intercepted except
 * where a test says so (an unreachable API, a failed save, a refused session).
 *
 * The café recording (s4c_main_D_botsort_R) has no table inventory. The demo switches to Otabek's
 * scripted hall run (demo1 / hall) in a fresh shared session: guests leave at 31 s, the
 * cleaning_opened event arrives at 76 s, the camera sees the table clear at 119 s. The presenter
 * presses "I'll take it" at the 80 s cue and "Mark as cleaned" at the 100 s cue: 4 s, 20 s, 24 s.
 *
 * Mode-specific tests skip themselves: camera verification on/off (GET .../cleaning-workflow) and
 * the reoccupation case, which needs SYNTHETIC events added to demo1 in the disposable test
 * database first (S8B2_REOCCUPIED=1).
 */
import { expect, test, type APIRequestContext, type Browser, type BrowserContext, type Page } from '@playwright/test'

const CAFE = 's4c_main_D_botsort_R'
const DEMO_RUN = 'demo1'
const INC = 'inc_T04_76000_d086020f'
const SHOTS = process.env.LIVE_SHOTS ?? 'screenshots/stage8b2/live'
const REOCCUPIED = process.env.S8B2_REOCCUPIED === '1'

type Json = Record<string, any> // eslint-disable-line @typescript-eslint/no-explicit-any

async function api(request: APIRequestContext, route: string): Promise<Json> {
  const res = await request.get(route)
  expect(res.status(), `${route} -> HTTP ${res.status()}`).toBe(200)
  return (await res.json()) as Json
}

async function verificationOn(request: APIRequestContext): Promise<boolean> {
  return (await api(request, `/api/v1/runs/${DEMO_RUN}/cleaning-workflow`)).camera_verification_enabled === true
}

async function newClient(browser: Browser, actor: string, options: Parameters<Browser['newContext']>[0] = {}) {
  const ctx: BrowserContext = await browser.newContext({ viewport: { width: 1366, height: 768 }, ...options })
  await ctx.addInitScript((a) => window.localStorage.setItem('rym.actor', a), actor)
  const page = await ctx.newPage()
  const errors: string[] = []
  page.on('console', (m) => m.type() === 'error' && errors.push(m.text()))
  page.on('pageerror', (e) => errors.push(String(e)))
  return { ctx, page, errors }
}

const guide = (page: Page) => page.getByTestId('demo-guide')
const demoRoot = (page: Page) => page.getByTestId('cleaning-demo')
const task = (page: Page) => page.getByTestId('task-T04')
const notifications = (page: Page) => page.getByTestId('demo-notification')
const playhead = async (page: Page) => Number(await demoRoot(page).getAttribute('data-at'))
/** The same page at another playhead (the demo keeps ?t= in the URL). */
function at(url: string, ms: number, view?: 'staff' | 'replay' | 'manager'): string {
  const u = new URL(url)
  u.searchParams.set('t', String(ms))
  if (view) u.hash = `#/${view}`
  return u.toString()
}
const quiet = async (page: Page) => {
  await page.mouse.move(5, 5)
  await page.waitForTimeout(350)
}

async function openCafe(page: Page, t = 150_000) {
  await page.goto(`/?source=api&run=${CAFE}&camera=G421&t=${t}&autoplay=0#/staff`)
  await expect(page.getByTestId('visitor-only')).toBeVisible({ timeout: 15_000 })
}

/** From the café's Staff page into the demo; returns the new shared session id. */
async function startDemo(page: Page): Promise<string> {
  await page.getByTestId('start-cleaning-demo').click()
  await expect(demoRoot(page)).toBeVisible({ timeout: 15_000 })
  await expect(guide(page)).toHaveAttribute('data-session', /^rs_/, { timeout: 15_000 })
  return (await guide(page).getAttribute('data-session')) as string
}

/**
 * Controls the notification covers at their centre (8E): the header navigation, the way back and
 * every visible button or slider of the current view.
 */
async function coveredByNotification(page: Page): Promise<string[]> {
  return page.evaluate(() => {
    const toast = document.querySelector('[data-testid="demo-notification"]')
    if (!toast) return []
    return [...document.querySelectorAll('a[href^="#/"], button, [role="slider"], [role="radio"], [role="tab"]')]
      .filter((el) => !toast.contains(el))
      .filter((el) => {
        const r = el.getBoundingClientRect()
        if (r.width === 0 || r.height === 0 || r.bottom < 0 || r.top > window.innerHeight) return false
        const hit = document.elementFromPoint(r.left + r.width / 2, Math.min(Math.max(r.top + r.height / 2, 0), window.innerHeight - 1))
        return hit !== null && toast.contains(hit)
      })
      .map((el) => (el.textContent || el.getAttribute('aria-label') || el.tagName).trim().slice(0, 40))
  })
}

async function board(request: APIRequestContext, session: string, asOf: number): Promise<Json> {
  return api(request, `/api/v1/runs/${DEMO_RUN}/replay-sessions/${session}/incidents?as_of_ms=${asOf}&camera_id=hall`)
}

test.describe.configure({ mode: 'serial' })

test('Staff on a visitor-only recording explains itself; table runs keep "All caught up"', async ({ browser }) => {
  const a = await newClient(browser, 'staff-alpha')
  await openCafe(a.page)
  await expect(a.page.getByTestId('visitor-only')).toContainText('This recording tracks visitor activity')
  await expect(a.page.getByText('All caught up')).toHaveCount(0)
  await expect(a.page.getByText(/No tables need attention/)).toHaveCount(0)
  await expect(a.page.getByText('Visitor activity only · this recording has no table monitoring.')).toBeVisible()
  await expect(a.page.getByTestId('cafe-analytics-link')).toHaveAttribute('href', '#/manager')
  await expect(a.page.getByTestId('start-cleaning-demo')).toBeVisible()
  await quiet(a.page)
  await a.page.screenshot({ path: `${SHOTS}/01_cafe_staff_1366.png` })
  // A table-enabled run with nothing open keeps the ordinary zero-task state.
  await a.page.goto(`/?source=api&run=${DEMO_RUN}&camera=hall&t=10000&autoplay=0#/staff`)
  await expect(a.page.getByText('All caught up')).toBeVisible({ timeout: 15_000 })
  await expect(a.page.getByTestId('visitor-only')).toHaveCount(0)
  expect(a.errors).toEqual([])
  await a.ctx.close()
})

test('an unreachable API or a refused session: a useful error, a retry, no switch and nothing faked', async ({ browser }) => {
  const a = await newClient(browser, 'staff-alpha')
  await openCafe(a.page)
  // 1) The API cannot be reached.
  await a.page.route('**/api/v1/runs/demo1/media', (route) => route.abort('connectionrefused'))
  await a.page.getByTestId('start-cleaning-demo').click()
  await expect(a.page.getByTestId('demo-error')).toContainText('The API is not reachable')
  await expect(a.page.getByTestId('visitor-only')).toBeVisible()
  expect(a.page.url()).toContain(`run=${CAFE}`)
  expect(a.page.url()).not.toContain('demo=')
  await expect(a.page.getByTestId('demo-error-technical')).toBeHidden() // technical text stays folded
  await quiet(a.page)
  await a.page.screenshot({ path: `${SHOTS}/02_start_error_1366.png` })
  await a.page.unroute('**/api/v1/runs/demo1/media')
  // 2) The session cannot be created (the API answers 503 once).
  let refused = 0
  await a.page.route('**/api/v1/runs/demo1/replay-sessions', async (route) => {
    if (route.request().method() === 'POST' && refused === 0) {
      refused += 1
      await route.fulfill({ status: 503, contentType: 'application/json', body: JSON.stringify({ error: { code: 'database_unavailable', message: 'Database unavailable' } }) })
    } else await route.fallback()
  })
  await a.page.getByTestId('demo-retry').click()
  await expect(a.page.getByTestId('demo-error')).toContainText('The demo session could not be created')
  await expect(a.page.getByTestId('visitor-only')).toBeVisible()
  // 3) Retry succeeds: the demo starts for real.
  await a.page.getByTestId('demo-retry').click()
  await expect(demoRoot(a.page)).toBeVisible({ timeout: 15_000 })
  await a.page.unroute('**/api/v1/runs/demo1/replay-sessions')
  await a.page.getByTestId('demo-back').click()
  await expect(a.page.getByTestId('visitor-only')).toBeVisible({ timeout: 15_000 })
  expect(a.errors.filter((e) => !/ERR_CONNECTION_REFUSED|status of 503|Failed to fetch/.test(e))).toEqual([])
  await a.ctx.close()
})

test('the full demo in two browsers: alert 76 s, claim 80 s, completion 100 s -> 4 s, 20 s, 24 s', async ({ browser, request }) => {
  test.skip(await verificationOn(request), 'MVP default: camera verification must be off')
  test.skip(REOCCUPIED, 'demo1 carries the synthetic reoccupation events in this database')
  test.setTimeout(240_000)
  const a = await newClient(browser, 'staff-alpha')
  const b = await newClient(browser, 'staff-bravo')

  // Launch from the café at 02:30 in Staff.
  await openCafe(a.page, 150_000)
  const session = await startDemo(a.page)
  await expect(a.page.getByTestId('demo-badge')).toHaveText('Illustrated demo')
  await expect(a.page.getByTestId('demo-back')).toHaveText('Back to Café · Recorded')
  await expect(a.page.getByTestId('provenance-badge').first()).toHaveText('Scripted demo')
  await expect(demoRoot(a.page)).toHaveAttribute('data-speed', '5')
  expect(a.page.url()).toContain(`run=${DEMO_RUN}`)
  expect(a.page.url()).toContain('demo=cleaning')
  // Starts near 00:26 and plays: the guests leave at 00:31, the dishes remain.
  await expect(demoRoot(a.page)).toHaveAttribute('data-playing', 'true')
  expect(await playhead(a.page)).toBeLessThan(31_000)
  await expect(guide(a.page)).toHaveAttribute('data-step', 'left', { timeout: 10_000 })
  await expect(a.page.getByTestId('scene')).toHaveAttribute('data-state', 'dirty')
  await expect(a.page.locator('[data-dishes]')).toHaveAttribute('data-dishes', 'shown')
  await quiet(a.page)
  await a.page.screenshot({ path: `${SHOTS}/03_guests_left_dishes_remain_1366.png` })

  // The alert: one notification, the task first, amber; then the presenter cue at 01:20.
  await expect(notifications(a.page)).toHaveCount(1, { timeout: 15_000 })
  await expect(notifications(a.page)).toContainText('Table 04 needs cleaning')
  await expect(notifications(a.page)).toContainText('Window')
  await expect(a.page.getByTestId('demo-announcer')).toHaveText('Table 04 needs cleaning, Window.')
  await expect(guide(a.page)).toHaveAttribute('data-paused', 'claim', { timeout: 15_000 })
  expect(await playhead(a.page)).toBe(80_000)
  await expect(demoRoot(a.page)).not.toHaveAttribute('data-playing', 'true')
  await expect(a.page.getByRole('tab', { name: 'Active · 1' })).toBeVisible()
  await expect(task(a.page)).toHaveAttribute('data-status', 'open')
  await expect(a.page.locator('[data-highlight]')).toHaveCount(1)
  await expect(guide(a.page)).toContainText('Raised 45s after the guests left')
  await quiet(a.page)
  await a.page.screenshot({ path: `${SHOTS}/04_alert_notification_claim_cue_1366.png` })

  // A second browser joins the same session with the page's link (no way back of its own).
  await b.page.goto(a.page.url())
  await expect(demoRoot(b.page)).toBeVisible({ timeout: 15_000 })
  await expect(guide(b.page)).toHaveAttribute('data-session', session)
  await expect(b.page.getByTestId('demo-back')).toHaveText('Leave demo')
  await expect(notifications(b.page)).toHaveCount(0) // b did not play across the alert

  // A failed save: nothing is shown as taken, the cue stays; the same press is retried.
  await a.page.route('**/api/v1/runs/demo1/incidents/*/actions', (route) => route.abort('connectionrefused'))
  await task(a.page).getByRole('button', { name: 'I’ll take it' }).click()
  await expect(task(a.page).getByTestId('action-error')).toContainText('Not confirmed')
  await expect(task(a.page)).toHaveAttribute('data-status', 'open')
  await expect(guide(a.page)).toHaveAttribute('data-paused', 'claim')
  await task(a.page).getByTestId('action-error').scrollIntoViewIfNeeded()
  await quiet(a.page)
  await a.page.screenshot({ path: `${SHOTS}/05_failed_save_retry_1366.png` })
  await a.page.unroute('**/api/v1/runs/demo1/incidents/*/actions')
  await task(a.page).getByRole('button', { name: 'Retry same action' }).click()
  await expect(guide(a.page)).toHaveAttribute('data-step', 'in_progress', { timeout: 10_000 })
  await expect(guide(a.page)).toContainText('In progress · staff-alpha (you)')
  await expect(notifications(a.page)).toHaveCount(0) // taken: the notification goes
  await quiet(a.page)
  await a.page.screenshot({ path: `${SHOTS}/06_in_progress_1366.png` })

  // The other employee cannot take or finish it.
  const second = await request.post(`/api/v1/runs/${DEMO_RUN}/incidents/${INC}/actions`, {
    data: { session_id: session, camera_id: 'hall', action_type: 'acknowledge', actor_id: 'staff-bravo', recording_ts_ms: 80_000, idempotency_key: 'bravo-claim' },
  })
  expect([second.status(), (await second.json()).error.details.reason]).toEqual([409, 'already_claimed'])
  await expect(task(b.page)).toHaveAttribute('data-status', 'acknowledged', { timeout: 10_000 })
  await expect(task(b.page).getByTestId('task-label')).toContainText('In progress · staff-alpha')

  // The replay continues by itself to the completion cue at 01:40.
  await expect(guide(a.page)).toHaveAttribute('data-paused', 'completion', { timeout: 15_000 })
  expect(await playhead(a.page)).toBe(100_000)
  await quiet(a.page)
  await a.page.screenshot({ path: `${SHOTS}/07_completion_cue_1366.png` })
  await task(a.page).getByTestId('mark-cleaned').click()

  // Completed: History at once, dishes cleared in the drawing only, figures from the session.
  await expect(guide(a.page)).toHaveAttribute('data-step', 'completed', { timeout: 10_000 })
  await expect(a.page.getByRole('tab', { name: /History · 1/ })).toHaveAttribute('aria-selected', 'true')
  await expect(task(a.page)).toHaveAttribute('data-status', 'completed')
  await expect(a.page.getByTestId('scene-status')).toHaveText('Completed · Staff confirmed')
  await expect(a.page.locator('[data-dishes]')).toHaveAttribute('data-dishes', 'cleared')
  await expect(a.page.getByTestId('scene')).toHaveAttribute('data-state', 'dirty') // the camera's raw state
  await expect(a.page.getByTestId('demo-figure-response')).toHaveText('4s', { timeout: 10_000 })
  await expect(a.page.getByTestId('demo-figure-claim')).toHaveText('20s')
  await expect(a.page.getByTestId('demo-figure-total')).toHaveText('24s')
  const w = (await board(request, session, 100_000)).workflow
  expect([w.alert_to_claim.mean_ms, w.assignment_to_completion.mean_ms, w.alert_to_completion.mean_ms, w.completed]).toEqual([4_000, 20_000, 24_000, 1])
  const stored = await api(request, `/api/v1/runs/${DEMO_RUN}/incidents/${INC}/actions?session_id=${session}&camera_id=hall&as_of_ms=119000`)
  expect((stored.history as Json[]).map((h) => [h.action_type, h.recording_ts_ms, h.actor_id])).toEqual([
    ['acknowledge', 80_000, 'staff-alpha'],
    ['staff_completed', 100_000, 'staff-alpha'],
  ])
  await quiet(a.page)
  await a.page.screenshot({ path: `${SHOTS}/08_completed_history_1366.png` })

  // Through the camera's own clear at 01:59 the staff completion stands.
  await a.page.getByRole('button', { name: 'Play', exact: true }).click()
  await expect(a.page.getByTestId('scene')).toHaveAttribute('data-state', 'clear', { timeout: 15_000 })
  await expect.poll(() => playhead(a.page), { timeout: 15_000 }).toBe(119_000)
  await expect(guide(a.page)).toHaveAttribute('data-step', 'completed')
  await expect(a.page.getByTestId('scene-status')).toHaveText('Completed · Staff confirmed')
  const end = await board(request, session, 119_000)
  expect(end.workflow).toMatchObject({ completed: 1, closed_by_camera: 0, outstanding: 0 })
  await quiet(a.page)
  await a.page.screenshot({ path: `${SHOTS}/09_camera_note_119s_1366.png` })

  // Reload: still the demo, still completed, no notification, the way back kept.
  await a.page.reload()
  await expect(guide(a.page)).toHaveAttribute('data-step', 'completed', { timeout: 15_000 })
  await expect(notifications(a.page)).toHaveCount(0)
  await expect(a.page.getByTestId('demo-back')).toHaveText('Back to Café · Recorded')

  // Replay shows the same illustration, also after a rewind.
  await a.page.getByRole('link', { name: 'Replay' }).first().click()
  await expect(a.page.getByTestId('scene-status')).toHaveText('Completed · Staff confirmed')
  await a.page.goto(at(a.page.url(), 90_000))
  await expect(a.page.getByTestId('scene-status')).toContainText('In progress', { timeout: 15_000 })
  await expect(a.page.locator('[data-dishes]')).toHaveAttribute('data-dishes', 'shown')
  await quiet(a.page)
  await a.page.screenshot({ path: `${SHOTS}/10_replay_rewind_90s_1366.png` })
  await a.page.goto(at(a.page.url(), 110_000))
  await expect(a.page.getByTestId('scene-status')).toHaveText('Completed · Staff confirmed', { timeout: 15_000 })
  await expect(a.page.locator('[data-dishes]')).toHaveAttribute('data-dishes', 'cleared')
  await quiet(a.page)
  await a.page.screenshot({ path: `${SHOTS}/11_replay_110s_completed_1366.png` })

  // A taken request never notifies again in this session, even when playback crosses 01:16 again (8E).
  await a.page.goto(at(a.page.url(), 70_000, 'staff'))
  await expect(guide(a.page)).toHaveAttribute('data-session', session, { timeout: 15_000 })
  await a.page.getByRole('button', { name: 'Play', exact: true }).click()
  for (let i = 0; i < 80 && (await playhead(a.page)) < 119_000; i += 1) {
    await a.page.waitForTimeout(200)
    expect(await notifications(a.page).count()).toBe(0)
  }
  // Replaying a finished request: no stale presenter cue stops the replay at 01:20 or 01:40.
  await expect.poll(() => playhead(a.page), { timeout: 10_000 }).toBe(119_000)
  await expect(guide(a.page)).toHaveAttribute('data-paused', '')
  await expect(guide(a.page)).toHaveAttribute('data-step', 'completed')

  // The second browser at 01:50: completed by staff-alpha; it cannot complete it again.
  await b.page.goto(at(b.page.url(), 110_000))
  await expect(guide(b.page)).toHaveAttribute('data-step', 'completed', { timeout: 15_000 })
  await expect(guide(b.page)).toContainText('Marked cleaned by staff-alpha at 01:40')
  await quiet(b.page)
  await b.page.screenshot({ path: `${SHOTS}/12_second_browser_110s_1366.png` })

  // Back in Staff: the manager summary in the same session.
  await a.page.goto(at(a.page.url(), 110_000, 'staff'))
  await a.page.getByTestId('demo-manager-link').click()
  const wf = a.page.getByTestId('workflow-panel')
  await expect(wf.getByTestId('wf-completed')).toContainText('1', { timeout: 10_000 })
  await expect(wf.getByTestId('wf-alert-to-claim')).toContainText('4s')
  await expect(wf.getByTestId('wf-assign-to-complete')).toContainText('20s')
  await expect(wf.getByTestId('wf-alert-to-complete')).toContainText('24s')
  await expect(wf.locator('[data-testid="wf-employee"][data-actor="staff-alpha"]')).toHaveAttribute('data-completed', '1')
  await expect(a.page.getByTestId('demo-bar')).toBeVisible()
  await quiet(a.page)
  await a.page.screenshot({ path: `${SHOTS}/13_manager_summary_1366.png`, fullPage: true })

  // Run again: a new clean session from 00:26; the first session keeps its actions.
  await a.page.getByRole('link', { name: 'Staff' }).first().click()
  await a.page.getByTestId('demo-run-again').click()
  await expect.poll(async () => guide(a.page).getAttribute('data-session'), { timeout: 15_000 }).not.toBe(session)
  const again = (await guide(a.page).getAttribute('data-session')) as string
  expect(again).toMatch(/^rs_/)
  await expect(demoRoot(a.page)).toHaveAttribute('data-playing', 'true', { timeout: 10_000 })
  await expect(notifications(a.page)).toHaveCount(1, { timeout: 20_000 }) // a new session, a new notification
  await expect(guide(a.page)).toHaveAttribute('data-paused', 'claim', { timeout: 15_000 })
  await expect(task(a.page)).toHaveAttribute('data-status', 'open')
  expect((await board(request, session, 119_000)).workflow.completed).toBe(1)
  expect((await board(request, again, 119_000)).workflow.completed).toBe(0)

  // Back to the café recording, at the same time and view; the demo session stays private.
  await a.page.getByTestId('demo-back').click()
  await expect(a.page.getByTestId('visitor-only')).toBeVisible({ timeout: 15_000 })
  expect(a.page.url()).toContain(`run=${CAFE}`)
  expect(a.page.url()).not.toContain('demo=')
  expect(a.page.url()).not.toContain('session=')
  expect(a.page.url()).toContain('#/staff')
  await expect(a.page.getByText('02:30 / 05:00')).toBeVisible()
  expect(await a.page.evaluate(() => window.localStorage.getItem('rym.session.demo1'))).toBeNull()
  await quiet(a.page)
  await a.page.screenshot({ path: `${SHOTS}/14_back_to_cafe_1366.png` })

  for (const c of [a, b]) expect(c.errors.filter((e) => !/status of 409|ERR_CONNECTION_REFUSED|Failed to fetch/.test(e))).toEqual([])
  await a.ctx.close()
  await b.ctx.close()
})

test('one notification: polling, view changes and a reload never duplicate it; View task focuses the task', async ({ browser, request }) => {
  test.skip(REOCCUPIED, 'demo1 carries the synthetic reoccupation events in this database')
  test.setTimeout(180_000)
  const a = await newClient(browser, 'staff-alpha')
  await openCafe(a.page)
  await startDemo(a.page)
  await expect(notifications(a.page)).toHaveCount(1, { timeout: 20_000 })
  await expect(guide(a.page)).toHaveAttribute('data-paused', 'claim', { timeout: 15_000 })
  // Several board polls (every 2 s while paused) later: still exactly one.
  for (let i = 0; i < 3; i += 1) {
    await a.page.waitForTimeout(2_200)
    await expect(notifications(a.page)).toHaveCount(1)
  }
  // Replay and back, the Staff tabs, and a reload: the same single notification.
  await a.page.getByRole('link', { name: 'Replay' }).first().click()
  await expect(notifications(a.page)).toHaveCount(1)
  expect(await coveredByNotification(a.page)).toEqual([])
  // Manager: the notification moves to the bottom right, clear of the transport and its links (8E).
  await a.page.getByRole('link', { name: 'Manager' }).first().click()
  await expect(notifications(a.page)).toHaveAttribute('data-placement', 'bottom')
  expect(await coveredByNotification(a.page)).toEqual([])
  await a.page.getByRole('link', { name: 'Staff' }).first().click()
  await a.page.getByRole('tab', { name: /History/ }).click()
  await a.page.getByRole('tab', { name: /Active/ }).click()
  await expect(notifications(a.page)).toHaveCount(1)
  await a.page.reload()
  await expect(guide(a.page)).toHaveAttribute('data-paused', 'claim', { timeout: 15_000 }) // the cue survives a reload
  await expect(notifications(a.page)).toHaveCount(1)
  // View task: the notification closes and focus lands on "I'll take it" (keyboard users).
  await a.page.getByTestId('demo-view-task').focus()
  await a.page.keyboard.press('Enter')
  await expect(notifications(a.page)).toHaveCount(0)
  await expect.poll(() => a.page.evaluate(() => document.activeElement?.textContent?.trim())).toBe('I’ll take it')
  // Closed stays closed, and the task stays open (nothing was pressed for the user).
  await a.page.reload()
  await expect(guide(a.page)).toHaveAttribute('data-paused', 'claim', { timeout: 15_000 })
  await expect(notifications(a.page)).toHaveCount(0)
  await expect(task(a.page)).toHaveAttribute('data-status', 'open')
  const session = (await guide(a.page).getAttribute('data-session')) as string
  expect((await board(request, session, 119_000)).incidents[0].hidden_later_actions).toBe(0)
  expect((await board(request, session, 80_000)).incidents[0].assignment).toBeNull()
  // Escape dismisses a notification too (new run, new session).
  await a.page.getByTestId('demo-back').click()
  await expect(a.page.getByTestId('visitor-only')).toBeVisible({ timeout: 15_000 })
  await startDemo(a.page)
  await expect(notifications(a.page)).toHaveCount(1, { timeout: 20_000 })
  await a.page.getByTestId('demo-dismiss').focus()
  await a.page.keyboard.press('Escape')
  await expect(notifications(a.page)).toHaveCount(0)
  await expect(guide(a.page)).toHaveAttribute('data-paused', 'claim', { timeout: 15_000 })
  await expect(task(a.page)).toHaveAttribute('data-status', 'open')
  // Ordinary controls still work: a seek with the scrubber passes the alert and both cues
  // without a notification or a pause; normal playback afterwards raises them as usual.
  await a.page.getByTestId('demo-back').click()
  await expect(a.page.getByTestId('visitor-only')).toBeVisible({ timeout: 15_000 })
  await startDemo(a.page)
  await expect(demoRoot(a.page)).toHaveAttribute('data-playing', 'true', { timeout: 10_000 })
  const scrubber = a.page.getByRole('slider', { name: 'Replay position' })
  await scrubber.focus()
  await a.page.keyboard.press('End')
  await expect.poll(() => playhead(a.page)).toBe(119_000)
  await expect(guide(a.page)).toHaveAttribute('data-paused', '')
  await expect(notifications(a.page)).toHaveCount(0)
  await a.page.keyboard.press('Home')
  await expect.poll(() => playhead(a.page)).toBeLessThan(1_000)
  await a.page.getByRole('button', { name: 'Play', exact: true }).click()
  await expect(notifications(a.page)).toHaveCount(1, { timeout: 25_000 })
  await expect(guide(a.page)).toHaveAttribute('data-paused', 'claim', { timeout: 15_000 })
  expect(a.errors).toEqual([])
  await a.ctx.close()
})

test('phone 390×844: the same demo, readable and without sideways scrolling', async ({ browser, request }) => {
  test.skip(await verificationOn(request), 'MVP default: camera verification must be off')
  test.skip(REOCCUPIED, 'demo1 carries the synthetic reoccupation events in this database')
  test.setTimeout(120_000)
  const a = await newClient(browser, 'staff-alpha', { viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true, deviceScaleFactor: 2 })
  await openCafe(a.page)
  await quiet(a.page)
  await a.page.screenshot({ path: `${SHOTS}/20_phone_cafe_390.png` })
  await startDemo(a.page)
  await expect(guide(a.page)).toHaveAttribute('data-paused', 'claim', { timeout: 30_000 })
  await expect(notifications(a.page)).toHaveCount(1)
  expect(await a.page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
  // 8E: on phones the notification sits at the bottom; the header navigation and the way back stay
  // clear, and with the end-of-page spacer every control can be scrolled clear of it.
  await a.page.evaluate(() => window.scrollTo(0, 0))
  const atTop = await coveredByNotification(a.page)
  for (const name of ['Staff', 'Manager', 'Replay', 'Back to Café · Recorded']) expect(atTop).not.toContain(name)
  await a.page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight))
  expect(await coveredByNotification(a.page)).toEqual([])
  await a.page.evaluate(() => window.scrollTo(0, 0))
  await quiet(a.page)
  await a.page.screenshot({ path: `${SHOTS}/21_phone_claim_cue_390.png` })
  await a.page.getByTestId('demo-view-task').click()
  await task(a.page).getByRole('button', { name: 'I’ll take it' }).click()
  await expect(guide(a.page)).toHaveAttribute('data-paused', 'completion', { timeout: 20_000 })
  await task(a.page).getByTestId('mark-cleaned').click()
  await expect(guide(a.page)).toHaveAttribute('data-step', 'completed', { timeout: 10_000 })
  await expect(a.page.getByTestId('demo-figure-total')).toHaveText('24s', { timeout: 10_000 })
  expect(await a.page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
  await a.page.evaluate(() => window.scrollTo(0, 0))
  await quiet(a.page)
  await a.page.screenshot({ path: `${SHOTS}/22_phone_completed_390.png` })
  await a.page.screenshot({ path: `${SHOTS}/23_phone_completed_full_390.png`, fullPage: true })
  expect(a.errors).toEqual([])
  await a.ctx.close()
})

test('reduced motion: the demo still works and the illustration does not animate', async ({ browser, request }) => {
  test.skip(REOCCUPIED, 'demo1 carries the synthetic reoccupation events in this database')
  test.skip(await verificationOn(request), 'MVP default: camera verification must be off')
  const a = await newClient(browser, 'staff-alpha', { reducedMotion: 'reduce' })
  await openCafe(a.page)
  await startDemo(a.page)
  await expect(guide(a.page)).toHaveAttribute('data-paused', 'claim', { timeout: 30_000 })
  const timing = await a.page.evaluate(() => {
    const guest = document.querySelector('.scene-guest')
    const pulse = document.querySelector('.scene-pulse')
    return { guest: guest ? getComputedStyle(guest).transitionDuration : null, pulse: pulse ? getComputedStyle(pulse).animationDuration : null }
  })
  expect(timing.guest).toMatch(/^(1e-05s|0\.00001s|0s)/)
  expect(timing.pulse).toMatch(/^(1e-05s|0\.00001s|0s)/)
  await expect(notifications(a.page)).toHaveCount(1)
  expect(a.errors).toEqual([])
  await a.ctx.close()
})

test('camera verification switched on: "Mark as cleaned" waits for the camera, the drawing keeps the dishes', async ({ browser, request }) => {
  test.skip(!(await verificationOn(request)), 'needs an API started with DELEVER_VISITORS_ENABLE_CAMERA_VERIFICATION=true')
  test.setTimeout(120_000)
  const a = await newClient(browser, 'staff-alpha')
  await openCafe(a.page)
  await startDemo(a.page)
  await expect(guide(a.page)).toHaveAttribute('data-paused', 'claim', { timeout: 30_000 })
  await task(a.page).getByRole('button', { name: 'I’ll take it' }).click()
  await expect(guide(a.page)).toHaveAttribute('data-paused', 'completion', { timeout: 20_000 })
  await task(a.page).getByTestId('mark-cleaned').click()
  await expect(guide(a.page)).toHaveAttribute('data-step', 'awaiting', { timeout: 10_000 })
  await expect(a.page.getByTestId('scene-status')).toContainText('Awaiting verification')
  await expect(a.page.locator('[data-dishes]')).toHaveAttribute('data-dishes', 'shown')
  await quiet(a.page)
  await a.page.screenshot({ path: `${SHOTS}/30_verification_on_awaiting_1366.png` })
  expect(a.errors).toEqual([])
  await a.ctx.close()
})

test('reoccupation before a claim (SYNTHETIC events in the disposable database): no claim cue, a review', async ({ browser, request }) => {
  test.skip(!REOCCUPIED, 'set S8B2_REOCCUPIED=1 after adding the synthetic reoccupation events to demo1')
  test.setTimeout(120_000)
  const a = await newClient(browser, 'staff-alpha')
  await openCafe(a.page)
  const session = await startDemo(a.page)
  await expect(notifications(a.page)).toHaveCount(1, { timeout: 20_000 })
  await expect(guide(a.page)).toHaveAttribute('data-step', 'ended', { timeout: 15_000 })
  await expect(guide(a.page)).toContainText('Guests sat down before the table was cleared')
  await expect(notifications(a.page)).toHaveCount(0)
  await expect.poll(() => playhead(a.page), { timeout: 15_000 }).toBeGreaterThan(81_000) // no cue: it kept playing
  await expect(a.page.getByTestId('scene-status')).toContainText('guests sat down before clearing')
  const refused = await request.post(`/api/v1/runs/${DEMO_RUN}/incidents/${INC}/actions`, {
    data: { session_id: session, camera_id: 'hall', action_type: 'acknowledge', actor_id: 'staff-alpha', recording_ts_ms: 80_000, idempotency_key: 'late-claim' },
  })
  expect([refused.status(), (await refused.json()).error.details.reason]).toEqual([409, 'reoccupied'])
  await quiet(a.page)
  await a.page.screenshot({ path: `${SHOTS}/40_reoccupied_review_1366.png` })
  expect(a.errors).toEqual([])
  await a.ctx.close()
})
