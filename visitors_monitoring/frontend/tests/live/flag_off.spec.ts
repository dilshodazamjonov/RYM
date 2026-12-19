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
