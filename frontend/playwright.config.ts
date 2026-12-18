import { defineConfig } from '@playwright/test'

export default defineConfig({
  testDir: './tests',
  timeout: 45_000,
  workers: 1,
  use: {
    baseURL: process.env.MINDMAP_E2E_URL || 'http://127.0.0.1:8080',
    channel: process.env.MINDMAP_BROWSER_CHANNEL || 'msedge',
    viewport: { width: 1440, height: 920 },
    screenshot: 'only-on-failure',
  },
})

