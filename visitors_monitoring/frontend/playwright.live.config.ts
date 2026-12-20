import { defineConfig, devices } from '@playwright/test'

/**
 * LIVE integration suites (real Vite -> FastAPI -> PostgreSQL). Nothing is intercepted
 * except explicit outage tests. They fail, not skip, when the API is unreachable.
 *   stage6   : RYM Stage 6 stack, 5B.2 routes on   (UI :5175 -> API :8011)
 *   flag-off : 5A.2 stack, 5B.2 routes off         (UI :5173 -> API :8000)
 *   stage7   : RYM Stage 7 stack, migration 0003   (UI :5185 -> API :8021)
 *   stage8b  : RYM Stage 8B stack, contract 1.1     (UI :5195 -> API :8031)
 *   stage8b1 : Stage 8B.1 MVP, camera verification off (UI :5195 -> API :8031)
 *   stage8b2 : Stage 8B.2 cleaning demo in Staff        (UI :5203 -> API :8033)
 *   cafe8d   : RYM Stage 8D café map stack          (UI :5204 -> API :8034)
 * stage7 and stage8b test camera verification after a completion: start their API with
 * DELEVER_VISITORS_ENABLE_CAMERA_VERIFICATION=true. stage6 and stage8b1 use the default (off).
 * Override with LIVE_S6_URL / LIVE_FLAGOFF_URL / LIVE_S7_URL / LIVE_S8B_URL / LIVE_S8B1_URL /
 * LIVE_S8B2_URL / LIVE_8D_URL.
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
    { name: 'stage6', testIgnore: /flag_off\.spec\.ts|stage7\.spec\.ts|stage8b[12]?\.spec\.ts|cafe8d\.spec\.ts/, use: { ...desktop, baseURL: process.env.LIVE_S6_URL ?? 'http://127.0.0.1:5175' } },
    {
      name: 'flag-off',
      testMatch: /live_api\.spec\.ts|flag_off\.spec\.ts/,
      use: { ...desktop, baseURL: process.env.LIVE_FLAGOFF_URL ?? 'http://127.0.0.1:5173' },
    },
    { name: 'stage7', testMatch: /stage7\.spec\.ts/, use: { ...desktop, baseURL: process.env.LIVE_S7_URL ?? 'http://127.0.0.1:5185' } },
    { name: 'stage8b', testMatch: /stage8b\.spec\.ts/, use: { ...desktop, baseURL: process.env.LIVE_S8B_URL ?? 'http://127.0.0.1:5195' } },
    { name: 'stage8b1', testMatch: /stage8b1\.spec\.ts/, use: { ...desktop, baseURL: process.env.LIVE_S8B1_URL ?? 'http://127.0.0.1:5195' } },
    { name: 'stage8b2', testMatch: /stage8b2\.spec\.ts/, use: { ...desktop, baseURL: process.env.LIVE_S8B2_URL ?? 'http://127.0.0.1:5203' } },
    { name: 'cafe8d', testMatch: /cafe8d\.spec\.ts/, use: { ...desktop, baseURL: process.env.LIVE_8D_URL ?? 'http://127.0.0.1:5204' } },
  ],
})
