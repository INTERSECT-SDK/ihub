import { defineConfig, devices } from '@playwright/test'

// CI serves the Hub dev server directly (http://127.0.0.1:3000/hub); every
// API request is faked in the browser, so Nginx is optional.
const hubUrl = process.env.PLAYWRIGHT_HUB_URL ?? 'http://127.0.0.1:8080/hub'

export default defineConfig({
  testDir: './e2e/launcher-tour',
  fullyParallel: false,
  retries: 0,
  workers: 1,
  reporter: [['list']],
  outputDir: 'output/playwright/launcher-tour-results',
  use: {
    baseURL: hubUrl,
    screenshot: 'only-on-failure',
    trace: 'retain-on-failure',
  },
  projects: [
    {
      name: 'chromium',
      use: { ...devices['Desktop Chrome'] },
    },
  ],
  webServer: {
    command: 'pnpm run dev',
    url: hubUrl,
    reuseExistingServer: true,
    timeout: 120_000,
  },
})
