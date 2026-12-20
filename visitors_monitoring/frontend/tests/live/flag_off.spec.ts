/** Flag-off API (5B.2 routes not registered): shared actions disabled, local demo behaviour kept. */
import { expect, test } from '@playwright/test'

test('flag-off API: shared actions are off, claims stay in this browser', async ({ page }) => {
  const errors: string[] = []
  page.on('console', (m) => m.type() === 'error' && errors.push(m.text()))
  await page.goto('/?source=api&run=demo1&camera=hall&t=80000#/staff')
  await expect(page.getByTestId('sync-status')).toHaveAttribute('data-as-of', '80000', { timeout: 10_000 })
  await expect(page.getByTestId('shared-off')).toContainText('not enabled on this API')
  await page.getByTestId('task-T04').getByRole('button', { name: 'I’ll take it' }).click()
  await expect(page.getByTestId('task-T04')).toHaveAttribute('data-status', 'acknowledged')
  await expect(page.getByTestId('task-T04').getByTestId('task-label')).toContainText('In progress · You')
  await expect(page.getByTestId('staff-mode-note')).toContainText('not enabled on this API')
  // The only expected error is the capability probe's 404 on the flag-off API.
  expect(errors.filter((e) => !e.includes('404'))).toEqual([])
})

test('flag-off API: café Manager falls back to figures and layout, and says time spent is unavailable', async ({ page }) => {
  const errors: string[] = []
  page.on('console', (m) => m.type() === 'error' && errors.push(m.text()))
  await page.goto('/?source=api&run=ve3_g421_cal_final_full&camera=G421#/manager')
  await expect(page.getByTestId('kpi-entries')).toHaveAttribute('data-value', /^\d+$/, { timeout: 10_000 })
  await expect(page.getByTestId('kpi-counter')).toHaveAttribute('data-value', /^\d+$/)
  // Time spent (default since 8D) and Visits by area both say why they are unavailable; nothing is faked.
  await expect(page.getByTestId('heat-unavailable')).toContainText('Time spent is not available here')
  await expect(page.getByTestId('heat-cells')).toHaveCount(0)
  await page.getByTestId('layer-traffic').click()
  await expect(page.getByTestId('heat-unavailable')).toContainText('Visits by area are not available here')
  await expect(page.getByTestId('traffic-areas')).toHaveCount(0)
  // Simpler view: the layout and the selectable places still work.
  await expect(page.getByTestId('cafe-layout')).toBeVisible()
  await page.getByTestId('map-label-entrance').click()
  await expect(page.getByTestId('kpi-entries')).toHaveAttribute('aria-pressed', 'true')
  await expect(page.getByTestId('activity')).toBeVisible()
  // The only expected errors are the 5B.2 capability probe's 404s.
  expect(errors.filter((e) => !e.includes('404'))).toEqual([])
})

test('flag-off API: the café cleaning demo says shared actions are off and stays on the recording (Stage 8B.2)', async ({ page }) => {
  const errors: string[] = []
  page.on('console', (m) => m.type() === 'error' && errors.push(m.text()))
  await page.goto('/?source=api&run=s4c_main_D_botsort_R&camera=G421&t=150000&autoplay=0#/staff')
  await expect(page.getByTestId('visitor-only')).toContainText('This recording tracks visitor activity', { timeout: 10_000 })
  await page.getByTestId('start-cleaning-demo').click()
  await expect(page.getByTestId('demo-error')).toContainText('Shared staff actions are switched off on this API')
  await expect(page.getByTestId('demo-error')).toContainText('Nothing is simulated')
  await page.getByText('Technical details').click()
  await expect(page.getByTestId('demo-error-technical')).toContainText('DELEVER_VISITORS_ENABLE_STAGE_5B2=true')
  // Nothing switched, nothing started.
  await expect(page.getByTestId('cleaning-demo')).toHaveCount(0)
  expect(page.url()).toContain('run=s4c_main_D_botsort_R')
  expect(page.url()).not.toContain('demo=')
  // The only expected errors are the 5B.2 capability probe's 404s.
  expect(errors.filter((e) => !e.includes('404'))).toEqual([])
})
