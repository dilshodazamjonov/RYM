import { defineConfig, devices } from '@playwright/test'

/**
 * Mocked browser suite. It always builds this working tree into .e2e-dist and serves it with
 * its OWN `vite preview` on a private port (default 5199, override with E2E_PORT); it never
 * reuses a running server. :5173 is the 5A.2 fallback demo (reusing it would test that server
 * instead of this tree), and a second dev server in this directory would share the live
 * demo's dependency cache (Vite's command lock refuses it). The preview of a separate static
 * folder shares nothing with the demos, so only it passes --bypass-lock.
 */
const PORT = Number(process.env.E2E_PORT ?? 5199)
if (PORT === 5173 || PORT === 5175) throw new Error(`E2E_PORT ${PORT} belongs to a demo server; choose a free port`)

export default defineConfig({
  testDir: './tests/e2e',
  timeout: 30_000,
  fullyParallel: true,
  reporter: [['list']],
  use: {
    baseURL: `http://127.0.0.1:${PORT}`,
    trace: 'retain-on-failure',
  },
  projects: [
    { name: 'desktop', use: { ...devices['Desktop Chrome'], viewport: { width: 1366, height: 768 } } },
    { name: 'phone', use: { ...devices['Pixel 7'], viewport: { width: 390, height: 844 } }, grep: /@phone/ },
  ],
  webServer: {
    command: `npm run build -- --outDir .e2e-dist --emptyOutDir && npx vite preview --bypass-lock --outDir .e2e-dist --host 127.0.0.1 --port ${PORT} --strictPort`,
    url: `http://127.0.0.1:${PORT}`,
    reuseExistingServer: false,
    timeout: 180_000,
  },
})
