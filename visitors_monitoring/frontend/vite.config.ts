/// <reference types="vitest/config" />
import path from 'node:path'
import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig, loadEnv } from 'vite'
import { localMedia } from './vite-local-media.ts'

// The read-only API adapter calls `${VITE_API_BASE}/api/v1/...`.
// With VITE_API_BASE empty (default) requests go to this dev server, which
// proxies /api to VITE_API_PROXY_TARGET (default http://127.0.0.1:8000).
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), 'VITE_')
  return {
    plugins: [react(), tailwindcss(), localMedia()],
    resolve: { alias: { '@': path.resolve(import.meta.dirname, './src') } },
    server: {
      host: '127.0.0.1',
      port: 5173,
      strictPort: false,
      proxy: {
        '/api': { target: env.VITE_API_PROXY_TARGET || 'http://127.0.0.1:8000', changeOrigin: false },
      },
    },
    preview: { host: '127.0.0.1', port: 4173 },
    test: { include: ['tests/unit/**/*.test.ts'], environment: 'node' },
  }
})
