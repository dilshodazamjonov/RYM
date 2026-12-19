import { defineConfig, devices } from '@playwright/test'

/**
 * LIVE integration suites (real Vite -> FastAPI -> PostgreSQL). Nothing is intercepted
 * except explicit outage tests. They fail, not skip, when the API is unreachable.
 *   stage6   : RYM Stage 6 stack, 5B.2 routes on   (UI :5175 -> API :8011)
 *   flag-off : 5A.2 stack, 5B.2 routes off         (UI :5173 -> API :8000)
 *   stage7   : RYM Stage 7 stack, migration 0003   (UI :5185 -> API :8021)
 * Override with LIVE_S6_URL / LIVE_FLAGOFF_URL / LIVE_S7_URL.
 */
const desktop = { ...devices['Desktop Chrome'], viewport: { width: 1366, height: 768 } }
export default defineConfig({
  testDir: './tests/live',
  timeout: 90_000,
  fullyParallel: false,
  workers: 1,
  reporter: [['list']],
  use: { trace: 'retain-on-failure' },
  projects: [
    { name: 'stage6', testIgnore: /flag_off\.spec\.ts|stage7\.spec\.ts/, use: { ...desktop, baseURL: process.env.LIVE_S6_URL ?? 'http://127.0.0.1:5175' } },
    {
      name: 'flag-off',
      testMatch: /live_api\.spec\.ts|flag_off\.spec\.ts/,
      use: { ...desktop, baseURL: process.env.LIVE_FLAGOFF_URL ?? 'http://127.0.0.1:5173' },
    },
    { name: 'stage7', testMatch: /stage7\.spec\.ts/, use: { ...desktop, baseURL: process.env.LIVE_S7_URL ?? 'http://127.0.0.1:5185' } },
  ],
})
