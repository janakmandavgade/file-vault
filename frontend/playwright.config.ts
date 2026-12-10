import { defineConfig, devices } from '@playwright/test';
import { APP_URL } from './e2e/docker';

/**
 * End-to-end tests against a fresh Docker stack (see e2e/global-setup.ts):
 * Postgres + Redis + the app (Django serving the built SPA) on port 8800.
 * Every test signs up its own users, so tests are independent.
 */
export default defineConfig({
  testDir: './e2e',
  fullyParallel: false,
  workers: 2,
  retries: 0,
  timeout: 120_000,
  expect: { timeout: 15_000 },
  reporter: process.env.E2E_REPORT_DIR
    ? [
        ['list'],
        ['html', { open: 'never', outputFolder: `${process.env.E2E_REPORT_DIR}/html` }],
        ['junit', { outputFile: `${process.env.E2E_REPORT_DIR}/junit.xml` }],
      ]
    : [['list'], ['html', { open: 'never' }]],
  outputDir: process.env.E2E_REPORT_DIR ? `${process.env.E2E_REPORT_DIR}/artifacts` : 'test-results',
  globalSetup: './e2e/global-setup.ts',
  globalTeardown: './e2e/global-teardown.ts',
  use: {
    baseURL: APP_URL,
    timezoneId: 'UTC',
    acceptDownloads: true,
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'], channel: process.env.PW_CHANNEL } }],
});
