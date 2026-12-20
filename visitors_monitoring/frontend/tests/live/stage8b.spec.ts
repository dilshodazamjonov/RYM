/**
 * Stage 8B LIVE suite: real Vite -> FastAPI -> PostgreSQL, two independent browser contexts.
 * Nothing is intercepted.
 *
 * Run syn_s8b_producer_v1_1 (SYNTHETIC, tests/fixtures/stage8b): Otabek's contract 1.1 state
 * machine on scripted observations, camera G421. All three alerts open at 01:41 (101 s):
 *  - T03: cleared, camera verified at 02:37 (157 s; clear surface first seen at 02:31);
 *  - T04: dirty monitoring switched off at 02:10 (130 s): dismissed, never a cleaning;
 *  - T05: guests sat down before clearing, review_needed at 02:21 (141 s).
 * Run syn_s8b_producer_e128e89 is the same story from the pre-1.1 producer (legacy dismissal).
 *
 * Stage 8B.1: this suite covers camera verification after a completion, which is now behind
 * DELEVER_VISITORS_ENABLE_CAMERA_VERIFICATION (off by default). Run it against an API started
 * with that switch on; the MVP default is covered by stage8b1.spec.ts.
 */
import { expect, test, type APIRequestContext, type Browser, type BrowserContext, type Page } from '@playwright/test'

const RUN = 'syn_s8b_producer_v1_1'
const LEGACY = 'syn_s8b_producer_e128e89'
const CAM = 'G421'
const INC = { T03: 'inc_T03_101000_36501d33', T04: 'inc_T04_101000_d1f3aab0', T05: 'inc_T05_101000_ada528a8' }
const SHOTS = process.env.LIVE_SHOTS ?? 'screenshots/stage8b/live'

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
async function openAt(page: Page, t: number, view: 'staff' | 'replay' | 'manager', session?: string, run = RUN) {
  nonce += 1
  const s = session ? `&session=${session}` : ''
  await page.goto(`/?source=api&run=${run}&camera=${CAM}${s}&t=${t}&autoplay=0&n=${nonce}#/${view}`)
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
async function quiet(page: Page) {
  await page.mouse.move(5, 5)
  await page.waitForTimeout(300)
}
async function board(request: APIRequestContext, session: string, asOf: number): Promise<Json> {
  return api(request, `/api/v1/runs/${RUN}/replay-sessions/${session}/incidents?as_of_ms=${asOf}&camera_id=${CAM}`)
}
const row = (b: Json, table: string): Json => (b.incidents as Json[]).find((r) => r.incident.table_id === table)!

test.describe.configure({ mode: 'serial' })

test('full workflow, monitoring switched off and reoccupation, in two browsers', async ({ browser, request }) => {
  const a = await newClient(browser, 'staff-alpha')
  const b = await newClient(browser, 'staff-bravo')

  // 01:45 - three requests "Needs cleaning"; alpha starts a shared session, bravo joins.
  await openAt(a.page, 105_000, 'staff')
  const session = await startSession(a.page)
  await openAt(a.page, 105_000, 'staff', session)
  await openAt(b.page, 105_000, 'staff', session)
  await expect(a.page.getByTestId('provenance-badge').first()).toHaveText('Synthetic test data')
  for (const t of ['T03', 'T04', 'T05']) {
    await expect(task(a.page, t)).toHaveAttribute('data-status', 'open')
    await expect(task(a.page, t).getByTestId('task-label')).toHaveAttribute('data-term', 'Needs cleaning')
  }

  // Both employees press "I'll take it" on T04 at the same moment: exactly one claim is stored.
  await expand(a.page, 'T04')
  await expand(b.page, 'T04')
  await Promise.all([
    task(a.page, 'T04').getByRole('button', { name: 'I’ll take it' }).click(),
    task(b.page, 'T04').getByRole('button', { name: 'I’ll take it' }).click(),
  ])
  await expect.poll(async () => row(await board(request, session, 105_000), 'T04').staff_status).toBe('assigned')
  const winner = row(await board(request, session, 105_000), 'T04').assignment.actor_id as string
  expect(['staff-alpha', 'staff-bravo']).toContain(winner)
  const loser = winner === 'staff-alpha' ? b : a
  await expect(loser.page.getByTestId('action-error')).toContainText(`Already taken by ${winner}`)
  const stored = (await api(request, `/api/v1/runs/${RUN}/incidents/${INC.T04}/actions?session_id=${session}&camera_id=${CAM}&as_of_ms=200000`)).history as Json[]
  expect(stored.filter((h) => h.action_type === 'acknowledge')).toHaveLength(1)

  // Alpha takes T03 and T05.
  for (const t of ['T03', 'T05']) {
    await expand(a.page, t)
    await task(a.page, t).getByRole('button', { name: 'I’ll take it' }).click()
    await expect(task(a.page, t)).toHaveAttribute('data-status', 'acknowledged')
    await expect(task(a.page, t).getByTestId('task-label')).toHaveAttribute('data-term', 'In progress')
  }
  await quiet(a.page)
  await a.page.screenshot({ path: `${SHOTS}/01_staff_in_progress_105s_alpha.png` })

  // 02:10 - dirty monitoring switched off for T04: the request ends, nothing is "cleared".
  await openAt(b.page, 131_000, 'staff', session)
  await expect(task(b.page, 'T04')).toHaveCount(0) // not in the active list any more
  await b.page.getByRole('tab', { name: /History/ }).click()
  await expect(task(b.page, 'T04')).toHaveAttribute('data-status', 'dismissed')
  await expect(task(b.page, 'T04').getByTestId('task-label')).toHaveAttribute('data-term', 'Monitoring disabled')
  await expect(task(b.page, 'T04').getByTestId('task-label')).not.toContainText(/clear/i)
  await task(b.page, 'T04').getByRole('button', { name: /Table 04/ }).click()
  await expect(task(b.page, 'T04').getByTestId('ended-note')).toContainText('not counted as a cleaning')
  await expect(task(b.page, 'T04').locator('[data-step="verified"]')).toContainText('Not verified')
  await quiet(b.page)
  await b.page.screenshot({ path: `${SHOTS}/02_staff_monitoring_disabled_131s_bravo.png` })
  // The API refuses any action on it.
  const late = await request.post(`/api/v1/runs/${RUN}/incidents/${INC.T04}/actions`, {
    data: { session_id: session, camera_id: CAM, action_type: 'staff_completed', actor_id: winner, recording_ts_ms: 131_000, idempotency_key: 'late-t04' },
  })
  expect(late.status()).toBe(409)
  expect((await late.json()).error.details.reason).toBe('monitoring_disabled')

  // 02:20 - alpha marks T03 cleaned: "Awaiting verification" until the camera confirms.
  await openAt(a.page, 140_000, 'staff', session)
  await expand(a.page, 'T03')
  await task(a.page, 'T03').getByTestId('mark-cleaned').click()
  await expect(task(a.page, 'T03')).toHaveAttribute('data-status', 'awaiting_verification')
  await expect(task(a.page, 'T03').getByTestId('task-label')).toHaveAttribute('data-term', 'Awaiting verification')

  // 02:21 - guests sit at T05 before clearing: alpha's assignment ends with a review record.
  await openAt(b.page, 141_000, 'staff', session)
  await b.page.getByRole('tab', { name: /History/ }).click()
  await expect(task(b.page, 'T05')).toHaveAttribute('data-status', 'reoccupied')
  await expect(task(b.page, 'T05').getByTestId('task-label')).toHaveAttribute('data-term', 'Needs review')
  const at141 = await board(request, session, 141_000)
  expect(row(at141, 'T05')).toMatchObject({ staff_status: 'reoccupied', assignment_active: false })
  expect((at141.active_assignments as Json[]).map((x) => x.table_id)).toEqual([])
  await quiet(b.page)
  await b.page.screenshot({ path: `${SHOTS}/03_staff_reoccupied_141s_bravo.png` })

  // 02:37 - camera confirms T03 clear: "Cleared", staff then camera verified.
  await openAt(a.page, 157_000, 'staff', session)
  await a.page.getByRole('tab', { name: /History/ }).click()
  await expect(task(a.page, 'T03')).toHaveAttribute('data-status', 'resolved')
  await expect(task(a.page, 'T03').getByTestId('task-label')).toHaveAttribute('data-term', 'Cleared')
  if ((await task(a.page, 'T03').getByTestId('resolved-measures').count()) === 0) await task(a.page, 'T03').getByRole('button', { name: /Table 03/ }).click()
  await expect(task(a.page, 'T03').locator('[data-step="verified"]')).toHaveAttribute('data-state', 'done')
  await expect(task(a.page, 'T03').getByTestId('alert-to-resolution')).toHaveText('56s')
  await quiet(a.page)
  await a.page.screenshot({ path: `${SHOTS}/04_staff_cleared_157s_alpha.png` })

  // Manager at 02:37 (end of this run's timeline): only T03 counts as a cleaning; T04 and T05 are separate outcomes.
  await openAt(b.page, 157_000, 'manager', session)
  const wf = b.page.getByTestId('workflow-panel')
  await expect(wf.getByTestId('wf-verified-after-staff')).toHaveText('1')
  await expect(wf.getByTestId('wf-camera-only')).toHaveText('0')
  await expect(wf.getByTestId('wf-monitoring-disabled')).toContainText('1')
  await expect(wf.getByTestId('wf-review')).toContainText('1 reoccupied before clearing')
  await expect(wf.getByTestId('wf-alert-to-ready')).toContainText('56s')
  await expect(wf.getByTestId('wf-complete-to-verify')).toContainText('17s')
  await expect(wf.getByTestId('wf-dirty-to-ready')).toContainText('1m 31s')
  await expect(wf).toContainText('none is hands-on cleaning time')
  const statuses = b.page.getByTestId('request-status')
  await expect(statuses).toHaveText([
    'Cleared · camera verified',
    'Monitoring disabled · closed without cleaning',
    'Needs review · guests sat down before clearing',
  ])
  await quiet(b.page)
  await b.page.screenshot({ path: `${SHOTS}/05_manager_outcomes_157s.png`, fullPage: true })
  const w = (await board(request, session, 157_000)).workflow
  expect(w).toMatchObject({ monitoring_disabled: 1, reoccupied: 1, outstanding: 0 })
  expect(w.alert_to_ready.count).toBe(1)
  expect(w.departure_to_dirty.median_ms).toBe(25_000)
  expect(w.dirty_to_alert.median_ms).toBe(35_000)

  // Seek back to 02:05: T04 is active again for its claimant; reload keeps the session.
  await openAt(b.page, 125_000, 'staff', session)
  await expect(task(b.page, 'T04')).toHaveAttribute('data-status', 'acknowledged')
  await expect(task(b.page, 'T05')).toHaveAttribute('data-status', 'acknowledged')
  await b.page.reload()
  await expect(b.page.getByTestId('shared-session').first()).toHaveAttribute('data-session', session, { timeout: 10_000 })
  // Reopen without ?session=: this browser restores its shared session and its claim.
  await openAt(b.page, 125_000, 'staff')
  await expect(b.page.getByTestId('shared-session').first()).toHaveAttribute('data-session', session, { timeout: 10_000 })
  await expect(task(b.page, 'T04')).toHaveAttribute('data-status', 'acknowledged', { timeout: 10_000 })

  for (const c of [a, b]) expect(c.errors.filter((e) => !e.includes('status of 409'))).toEqual([])
  await a.ctx.close()
  await b.ctx.close()
})

test('the pre-1.1 producer dismissal reads exactly like contract 1.1', async ({ browser, request }) => {
  const c = await newClient(browser, 'manager-charlie')
  const legacy = await api(request, `/api/v1/runs/${LEGACY}/analytics/incidents?as_of_ms=200000`)
  expect((legacy.incidents as Json[]).map((i) => [i.table_id, i.status, i.camera_verified])).toEqual([
    ['T03', 'resolved', true],
    ['T04', 'dismissed', false],
    ['T05', 'review', false],
  ])
  expect(legacy.performance).toMatchObject({ resolved_incidents: 1, dismissed_incidents: 1, review_incidents: 1 })
  await openAt(c.page, 157_000, 'manager', undefined, LEGACY)
  await expect(c.page.getByTestId('request-status')).toHaveText([
    'Cleared · camera verified',
    'Monitoring disabled · closed without cleaning',
    'Needs review · guests sat down before clearing',
  ])
  await expect(c.page.getByTestId('kpi-alert-to-resolution')).toContainText('1 camera-verified clearance')
  await quiet(c.page)
  await c.page.screenshot({ path: `${SHOTS}/06_manager_legacy_producer.png`, fullPage: true })
  expect(c.errors).toEqual([])
  await c.ctx.close()
})

test('the scripted hall demo is labelled illustrative everywhere', async ({ browser }) => {
  const c = await newClient(browser, 'staff-delta')
  for (const view of ['staff', 'manager'] as const) {
    nonce += 1
    await c.page.goto(`/?source=api&run=demo1&camera=hall&t=90000&autoplay=0&n=${nonce}#/${view}`)
    await expect(c.page.getByTestId('illustrative-notice')).toContainText('not camera inference')
    await expect(c.page.getByTestId('scope-text')).toContainText('Hall demo · Illustrative')
    await expect(c.page.getByTestId('provenance-badge').first()).toHaveText('Scripted demo')
  }
  nonce += 1
  await c.page.goto(`/?source=api&run=demo1&camera=hall&t=90000&autoplay=0&n=${nonce}#/replay`)
  await expect(c.page.getByTestId('illustrative-badge')).toBeVisible()
  await quiet(c.page)
  await c.page.screenshot({ path: `${SHOTS}/07_hall_demo_illustrative.png` })
  expect(c.errors).toEqual([])
  await c.ctx.close()
})

test('real camera inference run: polygons from the inventory sit on the same recording', async ({ browser, request }) => {
  // RYM_G421_CAL_FULL_CLIP: a full-resolution (1920x1072) H.264 copy of the 16:50 recording;
  // RYM_G421_CAL_CLIP: the 1280x715 annotated copy, which must be refused for this run.
  const clip = process.env.RYM_G421_CAL_FULL_CLIP
  const small = process.env.RYM_G421_CAL_CLIP
  test.skip(!clip, 'set RYM_G421_CAL_FULL_CLIP to a 1920x1072 H.264 copy of the 16:50 recording')
  const run = 'tbl8b_g421_cal_1650_v11'
  const meta = await api(request, `/api/v1/runs/${run}`)
  expect(meta.metadata.table_recordings.G421).toMatchObject({ width: 1920, height: 1072, frame_count: 9002, ts_convention: 'frame_index' })
  const media = await api(request, '/api/v1/runs/ve3_g421_cal_final_full/media')
  expect(media.cameras[0]).toMatchObject({ media_id: meta.metadata.table_recordings.G421.media_id, frame_count: 9002, duration_ms: 300033 })

  const c = await newClient(browser, 'manager-echo')
  nonce += 1
  await c.page.goto(`/?source=api&run=${run}&camera=${CAM}&t=0&autoplay=0&n=${nonce}#/replay`)
  await expect(c.page.getByTestId('scope-text')).toContainText('Camera inference (unvalidated)')
  await expect(c.page.getByTestId('provenance-badge').first()).toHaveText('Camera recording')
  if (small) {
    await c.page.getByRole('button', { name: 'Attach footage' }).click()
    await c.page.getByLabel('Video file').setInputFiles(small)
    await c.page.getByRole('checkbox').check()
    await c.page.getByRole('dialog').getByRole('button', { name: 'Attach footage' }).click()
    await expect(c.page.getByTestId('footage')).toHaveAttribute('data-check', 'refused', { timeout: 15_000 })
    await expect(c.page.getByText('camera G421 records 1920×1072')).toBeVisible()
    nonce += 1
    await c.page.goto(`/?source=api&run=${run}&camera=${CAM}&t=0&autoplay=0&n=${nonce}#/replay`)
  }
  await c.page.getByRole('button', { name: 'Attach footage' }).click()
  await c.page.getByLabel('Video file').setInputFiles(clip!)
  await c.page.getByRole('checkbox').check()
  await c.page.getByRole('dialog').getByRole('button', { name: 'Attach footage' }).click()
  await expect(c.page.getByTestId('footage')).toHaveAttribute('data-check', 'ok', { timeout: 15_000 })
  await expect(c.page.getByTestId('footage').locator('svg polygon')).toHaveCount(7)
  const slider = c.page.getByRole('slider', { name: 'Replay position' })
  await slider.focus()
  for (let i = 0; i < 30; i += 1) await c.page.keyboard.press('ArrowRight')
  await expect.poll(() => c.page.locator('video').evaluate((v: HTMLVideoElement) => Math.round(v.currentTime))).toBe(30)
  await quiet(c.page)
  await c.page.screenshot({ path: `${SHOTS}/08_real_inference_polygons_on_footage_30s.png` })
  expect(c.errors).toEqual([])
  await c.ctx.close()
})

test('verified combined run: tables and door events of the same recording on one timeline', async ({ browser, request }) => {
  const run = 've3_g421_cal_final_full'
  const tableEvents = await api(request, `/api/v1/runs/${run}/events?limit=1&type=table_state`)
  test.skip((tableEvents.items as Json[]).length === 0, 'combined table events not imported into this stack')
  const clip = process.env.RYM_G421_CAL_FULL_CLIP
  const meta = await api(request, `/api/v1/runs/${run}`)
  const media = await api(request, `/api/v1/runs/${run}/media`)
  // The table pipeline's manifest and our decoder report describe the same file.
  expect(meta.metadata.table_recordings.G421).toMatchObject({ media_id: media.cameras[0].media_id, frame_count: media.cameras[0].frame_count })
  const visitors = await api(request, `/api/v1/runs/${run}/analytics/visitors?as_of_ms=60000`)
  const entries60 = (visitors.cameras as Json[])[0].entries as number

  const c = await newClient(browser, 'manager-foxtrot')
  nonce += 1
  await c.page.goto(`/?source=api&run=${run}&camera=${CAM}&t=60000&autoplay=0&n=${nonce}#/manager`)
  await expect(c.page.getByTestId('provenance-badge').first()).toHaveText('Camera recording')
  await expect(c.page.getByTestId('combined-door-summary')).toBeVisible({ timeout: 10_000 })
  await expect(c.page.getByTestId('workflow-panel')).toBeVisible()
  await quiet(c.page)
  await c.page.screenshot({ path: `${SHOTS}/09_combined_manager_60s.png`, fullPage: true })

  nonce += 1
  await c.page.goto(`/?source=api&run=${run}&camera=${CAM}&t=60000&autoplay=0&n=${nonce}#/replay`)
  await c.page.getByRole('radio', { name: 'Manager' }).click()
  await expect(c.page.getByTestId('door-entries')).toHaveText(String(entries60))
  if (clip) {
    await c.page.getByRole('button', { name: 'Attach footage' }).click()
    await c.page.getByLabel('Video file').setInputFiles(clip)
    await c.page.getByRole('checkbox').check()
    await c.page.getByRole('dialog').getByRole('button', { name: 'Attach footage' }).click()
    await expect(c.page.getByTestId('footage')).toHaveAttribute('data-check', 'ok', { timeout: 15_000 })
    await expect(c.page.getByTestId('footage').locator('svg polygon')).toHaveCount(7)
    await expect.poll(() => c.page.locator('video').evaluate((v: HTMLVideoElement) => Math.round(v.currentTime))).toBe(60)
  }
  await quiet(c.page)
  await c.page.screenshot({ path: `${SHOTS}/10_combined_replay_60s.png` })
  expect(c.errors).toEqual([])
  await c.ctx.close()
})

test('pre-1.1 events moved onto the frame grid keep their ids and original times', async ({ request }) => {
  const run = 'tbl8a_g421_cal_1650_auto'
  const res = await request.get(`/api/v1/runs/${run}/events?limit=5`)
  test.skip(res.status() === 404, 'legacy run not imported into this stack')
  const items = (await res.json()).items as Json[]
  expect(items.length).toBeGreaterThan(0)
  for (const e of items) {
    expect(e.camera_id).toBe('G421')
    expect(e.producer_camera_id).toBe('cam_g421')
    expect(e.producer_ts_ms - e.ts_ms).toBe(67)
  }
  expect(items[0].event_id).toBe('t_T01_2067_9abcf7f2f5') // the producer id, unchanged
})
