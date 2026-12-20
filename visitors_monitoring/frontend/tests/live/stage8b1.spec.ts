/**
 * Stage 8B.1 LIVE suite (MVP): real Vite -> FastAPI -> PostgreSQL, two independent browser
 * contexts, camera verification switched off (the default). Nothing is intercepted.
 *
 * demo1 (Otabek's sample, labelled "Scripted demo"): T04 alert at 01:16 (76 s). The staff presses
 * are the scripted scenario from the 8B.1 brief: "I'll take it" at 80 s, "Mark as cleaned" at
 * 100 s. Expected: response 4 s, claim to completion 20 s, alert to completion 24 s, the task closes
 * at once, and the camera's own resolution at 119 s neither duplicates nor overwrites it.
 *
 * syn_s8b1_cycles (SYNTHETIC, tests/fixtures/stage8b1): T31 re-raised for the same visit after a
 * camera dropout, T32 a genuinely new visit, T33 a table the camera loses and never resolves.
 */
import { expect, test, type APIRequestContext, type Browser, type BrowserContext, type Page } from '@playwright/test'

const SHOTS = process.env.LIVE_SHOTS ?? 'screenshots/stage8b1/live'
const DEMO = { run: 'demo1', cam: 'hall', inc: 'inc_T04_76000_d086020f' }
const SYN = { run: 'syn_s8b1_cycles', cam: 'hall' }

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
async function openAt(page: Page, run: { run: string; cam: string }, t: number, view: 'staff' | 'replay' | 'manager', session?: string) {
  nonce += 1
  const s = session ? `&session=${session}` : ''
  await page.goto(`/?source=api&run=${run.run}&camera=${run.cam}${s}&t=${t}&autoplay=0&n=${nonce}#/${view}`)
  await expect(page.getByTestId('sync-status')).toHaveAttribute('data-as-of', String(t), { timeout: 10_000 })
  if (session && view !== 'manager') await expect(page.getByTestId('shared-session').first()).toHaveAttribute('data-session', session, { timeout: 10_000 })
}

async function startSession(page: Page): Promise<string> {
  await page.getByRole('button', { name: /Start shared session|New clean session/ }).first().click()
  const bar = page.getByTestId('shared-session').first()
  await expect(bar).toHaveAttribute('data-session', /^rs_/, { timeout: 10_000 })
  return (await bar.getAttribute('data-session')) as string
}

const task = (page: Page, table: string, status?: string) =>
  status ? page.locator(`[data-testid="task-${table}"][data-status="${status}"]`) : page.getByTestId(`task-${table}`)
async function expand(page: Page, table: string) {
  const card = task(page, table)
  if ((await card.getByTestId('workflow-steps').count()) === 0) await card.getByRole('button', { name: new RegExp(`Table ${table.slice(1)}`) }).click()
  await expect(card.getByTestId('workflow-steps')).toBeVisible()
}
/** Open a closed card's details (a click on an already selected card would close it). */
async function showClosed(page: Page, table: string, status = 'completed') {
  const card = task(page, table, status)
  if ((await card.getByTestId(status === 'repeat' ? 'ended-note' : 'completion-measures').count()) === 0)
    await card.getByRole('button', { name: new RegExp(`Table ${table.slice(1)}`) }).click()
}
async function quiet(page: Page) {
  await page.mouse.move(5, 5)
  await page.waitForTimeout(400)
}
async function board(request: APIRequestContext, run: { run: string; cam: string }, session: string, asOf: number): Promise<Json> {
  return api(request, `/api/v1/runs/${run.run}/replay-sessions/${session}/incidents?as_of_ms=${asOf}&camera_id=${run.cam}`)
}
const rowOf = (b: Json, incident: string): Json => (b.incidents as Json[]).find((r) => r.incident.incident_id === incident)!
async function post(request: APIRequestContext, run: string, incident: string, data: Json) {
  return request.post(`/api/v1/runs/${run}/incidents/${incident}/actions`, { data })
}

test.describe.configure({ mode: 'serial' })

test('demo1: claim 80 s, mark cleaned 100 s, two browsers, camera resolution at 119 s ignored', async ({ browser, request }) => {
  const a = await newClient(browser, 'staff-alpha')
  const b = await newClient(browser, 'staff-bravo')

  // 01:20 - alpha starts a shared session, bravo joins; the alert is "Needs cleaning".
  await openAt(a.page, DEMO, 80_000, 'staff')
  const session = await startSession(a.page)
  await openAt(a.page, DEMO, 80_000, 'staff', session)
  await openAt(b.page, DEMO, 80_000, 'staff', session)
  await expect(a.page.getByTestId('provenance-badge').first()).toHaveText('Scripted demo')
  await expect(task(a.page, 'T04')).toHaveAttribute('data-status', 'open')
  await expect(task(a.page, 'T04').getByTestId('task-label')).toHaveAttribute('data-term', 'Needs cleaning')

  // Both press "I'll take it" at once: exactly one claim is stored.
  await expand(a.page, 'T04')
  await expand(b.page, 'T04')
  await Promise.all([
    task(a.page, 'T04').getByRole('button', { name: 'I’ll take it' }).click(),
    task(b.page, 'T04').getByRole('button', { name: 'I’ll take it' }).click(),
  ])
  await expect.poll(async () => rowOf(await board(request, DEMO, session, 80_000), DEMO.inc).staff_status).toBe('assigned')
  const winner = rowOf(await board(request, DEMO, session, 80_000), DEMO.inc).assignment.actor_id as string
  const [owner, other] = winner === 'staff-alpha' ? [a, b] : [b, a]
  const otherId = winner === 'staff-alpha' ? 'staff-bravo' : 'staff-alpha'
  await expect(other.page.getByTestId('action-error')).toContainText(`Already taken by ${winner}`)

  // 01:40 - the other employee cannot finish someone else's task.
  await openAt(other.page, DEMO, 100_000, 'staff', session)
  await expand(other.page, 'T04')
  await expect(task(other.page, 'T04').getByTestId('mark-cleaned')).toBeDisabled()
  await expect(task(other.page, 'T04').getByTestId('mark-cleaned-note')).toContainText(`Assigned to ${winner}`)
  const stolen = await post(request, DEMO.run, DEMO.inc, {
    session_id: session, camera_id: DEMO.cam, action_type: 'staff_completed', actor_id: otherId, recording_ts_ms: 100_000, idempotency_key: 'steal',
  })
  expect([stolen.status(), (await stolen.json()).error.details.reason]).toEqual([409, 'not_assignee'])

  // The assignee marks it cleaned: the task closes at once and moves to history.
  await openAt(owner.page, DEMO, 100_000, 'staff', session)
  await expand(owner.page, 'T04')
  await task(owner.page, 'T04').getByTestId('mark-cleaned').click()
  await expect(owner.page.getByRole('tab', { name: /Active · 0/ })).toBeVisible({ timeout: 10_000 })
  await owner.page.getByRole('tab', { name: /History/ }).click()
  await expect(task(owner.page, 'T04')).toHaveAttribute('data-status', 'completed')
  await expect(task(owner.page, 'T04').getByTestId('task-label')).toHaveAttribute('data-term', 'Completed')
  await expect(task(owner.page, 'T04').getByTestId('task-label')).toHaveText(`Completed · marked cleaned by ${winner} (you) at 01:40`)
  await expect(owner.page.getByText(/Awaiting verification|Waiting for the camera|camera check continues/)).toHaveCount(0)
  await showClosed(owner.page, 'T04')
  await expect(task(owner.page, 'T04').getByTestId('alert-to-claim')).toHaveText('4s')
  await expect(task(owner.page, 'T04').getByTestId('claim-to-completion')).toHaveText('20s')
  await expect(task(owner.page, 'T04').getByTestId('alert-to-completion')).toHaveText('24s')
  await quiet(owner.page)
  await owner.page.screenshot({ path: `${SHOTS}/01_staff_completed_100s_owner.png` })

  // The other browser sees it completed without reloading (shared session polling).
  await other.page.getByRole('tab', { name: /History/ }).click()
  await expect(task(other.page, 'T04')).toHaveAttribute('data-status', 'completed', { timeout: 10_000 })
  await expect(task(other.page, 'T04').getByTestId('task-label')).toContainText(`marked cleaned by ${winner}`)

  // A second completion is refused.
  const again = await post(request, DEMO.run, DEMO.inc, {
    session_id: session, camera_id: DEMO.cam, action_type: 'staff_completed', actor_id: winner, recording_ts_ms: 101_000, idempotency_key: 'twice',
  })
  expect([again.status(), (await again.json()).error.details.reason]).toEqual([409, 'already_completed'])

  // Manager at 01:40: business figures from the stored actions.
  await openAt(other.page, DEMO, 100_000, 'manager', session)
  const wf = other.page.getByTestId('workflow-panel')
  await expect(wf.getByTestId('wf-completed')).toContainText('1')
  await expect(wf.getByTestId('wf-outstanding')).toContainText('0')
  await expect(wf.getByTestId('wf-alert-to-claim')).toContainText('4s')
  await expect(wf.getByTestId('wf-assign-to-complete')).toContainText('20s')
  await expect(wf.getByTestId('wf-alert-to-complete')).toContainText('24s')
  await expect(wf.getByTestId('wf-employee')).toHaveAttribute('data-actor', winner)
  await expect(wf.getByTestId('wf-employee')).toContainText('demo label')
  await expect(wf.getByTestId('wf-note')).toContainText('not verified physical cleaning time')
  await expect(wf.getByTestId('wf-complete-to-verify')).toHaveCount(0)
  await expect(other.page.getByTestId('request-status')).toHaveText([`Completed · ${winner} (demo label)`])
  await expect(other.page.getByTestId('kpi-alert-to-resolution')).toHaveCount(0)
  // The camera analytics and the replay agree on camera facts; staff outcomes never cause a mismatch.
  await expect(other.page.getByText(/replay and API differ/i)).toHaveCount(0)
  await quiet(other.page)
  await other.page.screenshot({ path: `${SHOTS}/02_manager_figures_100s.png`, fullPage: true })

  // 01:59 - the camera's own resolution arrives (the end of demo1): still one staff completion, nothing reopened.
  const later = await board(request, DEMO, session, 119_000)
  expect(rowOf(later, DEMO.inc)).toMatchObject({ staff_status: 'completed', incident: { status: 'resolved', resolved_at_ms: 119_000 } })
  expect(later.workflow).toMatchObject({ completed: 1, closed_by_camera: 0, outstanding: 0 })
  expect(later.workflow.alert_to_completion).toMatchObject({ count: 1, mean_ms: 24_000 })
  await openAt(other.page, DEMO, 119_000, 'manager', session)
  await expect(other.page.getByTestId('workflow-panel').getByTestId('wf-completed')).toContainText('1')
  await expect(other.page.getByTestId('request-status')).toHaveText([`Completed · ${winner} (demo label)`])

  // Refresh: the owner's browser restores its session and the completed task.
  await owner.page.reload()
  await openAt(owner.page, DEMO, 119_000, 'staff')
  await expect(owner.page.getByTestId('shared-session').first()).toHaveAttribute('data-session', session, { timeout: 10_000 })
  await owner.page.getByRole('tab', { name: /History/ }).click()
  await expect(task(owner.page, 'T04')).toHaveAttribute('data-status', 'completed', { timeout: 10_000 })
  await showClosed(owner.page, 'T04')
  await expect(task(owner.page, 'T04').getByTestId('completed-by')).toContainText(winner)

  // Replay (40/60) at 01:40 shows the completed task; rewinding restores the history.
  await openAt(owner.page, DEMO, 100_000, 'replay', session)
  // Stage 8B.2: the illustration reads "Completed · Staff confirmed" and clears the dishes.
  await expect(owner.page.getByTestId('scene-status')).toHaveText('Completed · Staff confirmed')
  await expect(owner.page.getByText(/replay and API differ/i)).toHaveCount(0)
  await quiet(owner.page)
  await owner.page.screenshot({ path: `${SHOTS}/03_replay_completed_100s.png` })
  await openAt(owner.page, DEMO, 90_000, 'replay', session)
  await expect(task(owner.page, 'T04')).toHaveAttribute('data-status', 'acknowledged', { timeout: 10_000 })
  await openAt(owner.page, DEMO, 79_000, 'staff', session)
  await expect(task(owner.page, 'T04')).toHaveAttribute('data-status', 'open', { timeout: 10_000 })
  await openAt(owner.page, DEMO, 70_000, 'staff', session)
  await expect(task(owner.page, 'T04')).toHaveCount(0)
  await openAt(owner.page, DEMO, 119_000, 'replay', session)
  // Stage 8B.2: the staff completion stands through the camera's own clear at 01:59.
  await expect(owner.page.getByTestId('scene-status')).toHaveText('Completed · Staff confirmed')

  for (const c of [a, b]) expect(c.errors.filter((e) => !e.includes('status of 409'))).toEqual([])
  await a.ctx.close()
  await b.ctx.close()
})

test('same visit vs new visit, camera dropout, no camera resolution (SYNTHETIC)', async ({ browser, request }) => {
  const a = await newClient(browser, 'staff-alpha')
  const b = await newClient(browser, 'staff-bravo')
  await openAt(a.page, SYN, 60_000, 'staff')
  const session = await startSession(a.page)
  await openAt(a.page, SYN, 60_000, 'staff', session)
  await openAt(b.page, SYN, 60_000, 'staff', session)
  await expect(a.page.getByTestId('provenance-badge').first()).toHaveText('Synthetic test data')

  // 01:00 - alpha takes T31 and T33 (the camera has just lost T33); bravo takes T32.
  for (const t of ['T31', 'T33']) {
    await expand(a.page, t)
    await task(a.page, t).getByRole('button', { name: 'I’ll take it' }).click()
    await expect(task(a.page, t)).toHaveAttribute('data-status', 'acknowledged')
  }
  await expect(task(a.page, 'T33')).toContainText('Camera view lost')
  await expand(b.page, 'T32')
  await task(b.page, 'T32').getByRole('button', { name: 'I’ll take it' }).click()
  await expect(task(b.page, 'T32')).toHaveAttribute('data-status', 'acknowledged')

  // 01:10 - T33 marked cleaned while the camera cannot see it: completed, no camera result needed.
  await openAt(a.page, SYN, 70_000, 'staff', session)
  await expand(a.page, 'T33')
  await task(a.page, 'T33').getByTestId('mark-cleaned').click()
  await expect(task(a.page, 'T33')).toHaveCount(0, { timeout: 10_000 })
  // 01:20 - T31 by alpha, T32 by bravo.
  await openAt(a.page, SYN, 80_000, 'staff', session)
  await expand(a.page, 'T31')
  await task(a.page, 'T31').getByTestId('mark-cleaned').click()
  await expect(task(a.page, 'T31')).toHaveCount(0, { timeout: 10_000 })
  await openAt(b.page, SYN, 80_000, 'staff', session)
  await expand(b.page, 'T32')
  await task(b.page, 'T32').getByTestId('mark-cleaned').click()
  await expect(b.page.getByRole('tab', { name: /Active · 0/ })).toBeVisible({ timeout: 10_000 })

  // 02:30 - the camera re-raised T31 at 02:20 for the same visit: a repeat, not a new task.
  await openAt(b.page, SYN, 150_000, 'staff', session)
  await expect(b.page.getByRole('tab', { name: /Active · 0/ })).toBeVisible()
  await b.page.getByRole('tab', { name: /History/ }).click()
  await expect(task(b.page, 'T31', 'repeat')).toHaveCount(1)
  await expect(task(b.page, 'T31', 'repeat').getByTestId('task-label')).toHaveAttribute('data-term', 'Completed')
  await expect(task(b.page, 'T33', 'completed')).toHaveCount(1)
  const at150 = await board(request, SYN, session, 150_000)
  expect(rowOf(at150, 'inc_syn_T31_b')).toMatchObject({ staff_status: 'repeat_alert', repeat_of: { incident_id: 'inc_syn_T31_a', completed_at_ms: 80_000 } })
  expect(rowOf(at150, 'inc_syn_T33_a')).toMatchObject({ staff_status: 'completed', incident: { status: 'open' } })
  expect(rowOf(at150, 'inc_syn_T32_a')).toMatchObject({ staff_status: 'completed', incident: { status: 'resolved' } })
  const repeat = await post(request, SYN.run, 'inc_syn_T31_b', {
    session_id: session, camera_id: SYN.cam, action_type: 'acknowledge', actor_id: 'staff-bravo', recording_ts_ms: 150_000, idempotency_key: 'repeat',
  })
  expect([repeat.status(), (await repeat.json()).error.details.reason]).toEqual([409, 'repeat_alert'])
  await quiet(b.page)
  await b.page.screenshot({ path: `${SHOTS}/04_staff_history_repeat_150s.png` })

  // 02:45 - new guests sat at T32 after the first request and left: a genuinely new request.
  await openAt(b.page, SYN, 165_000, 'staff', session)
  await expect(task(b.page, 'T32')).toHaveAttribute('data-status', 'open')
  await expand(b.page, 'T32')
  await task(b.page, 'T32').getByRole('button', { name: 'I’ll take it' }).click()
  await expect(task(b.page, 'T32')).toHaveAttribute('data-status', 'acknowledged')
  await openAt(b.page, SYN, 170_000, 'staff', session)
  await expand(b.page, 'T32')
  await task(b.page, 'T32').getByTestId('mark-cleaned').click()
  await expect(b.page.getByRole('tab', { name: /Active · 0/ })).toBeVisible({ timeout: 10_000 })

  // Manager: four staff completions, two per employee, the repeat alert not counted.
  await openAt(a.page, SYN, 170_000, 'manager', session)
  const wf = a.page.getByTestId('workflow-panel')
  await expect(wf.getByTestId('wf-completed')).toContainText('4')
  await expect(wf.getByTestId('wf-completed')).toContainText('1 repeat alert for a table already cleaned, not counted')
  await expect(wf.getByTestId('wf-outstanding')).toContainText('0')
  await expect(wf.locator('[data-testid="wf-employee"][data-actor="staff-alpha"]')).toHaveAttribute('data-completed', '2')
  await expect(wf.locator('[data-testid="wf-employee"][data-actor="staff-bravo"]')).toHaveAttribute('data-completed', '2')
  await quiet(a.page)
  await a.page.screenshot({ path: `${SHOTS}/05_manager_cycles_170s.png`, fullPage: true })
  const w = (await board(request, SYN, session, 170_000)).workflow
  expect(w).toMatchObject({ completed: 4, repeat_alerts: 1, outstanding: 0, closed_by_camera: 0 })
  expect(w.alert_to_claim.count).toBe(4)
  expect(w.alert_to_completion.count).toBe(4)

  for (const c of [a, b]) expect(c.errors.filter((e) => !e.includes('status of 409'))).toEqual([])
  await a.ctx.close()
  await b.ctx.close()
})
