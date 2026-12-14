import { defineConfig, devices } from '@playwright/test';
import { join } from 'node:path';
const run = process.env['PARKVISION_E2E_RUN'] ?? 'browser';
if (!/^[a-z0-9-]+$/.test(run)) throw new Error('Invalid E2E run name');
const work = process.env['PARKVISION_M6_WORK'];
if (!work) throw new Error('PARKVISION_M6_WORK must name the owned, external M6 fixture directory');
export default defineConfig({
  testDir: './e2e',
  fullyParallel: false,
  workers: 1,
  timeout: 60000,
  retries: 0,
  outputDir: join(work, 'evidence', run + '-results'),
  reporter: [['list'], ['json', { outputFile: join(work, 'evidence', run + '-results.json') }]],
  use: {
    baseURL: process.env['PARKVISION_E2E_URL'] ?? 'https://localhost:54446',
    ignoreHTTPSErrors: true,
    trace: 'off',
    screenshot: 'only-on-failure',
    video: 'off',
  },
  projects: [
    {
      name: 'chromium',
      use: { ...devices['Desktop Chrome'], viewport: { width: 1512, height: 1080 } },
    },
    {
      name: 'firefox',
      use: {
        ...devices['Desktop Firefox'],
        viewport: { width: 1440, height: 1000 },
        launchOptions: { firefoxUserPrefs: { 'permissions.default.geo': 2 } },
      },
    },
    { name: 'mobile', use: { ...devices['iPhone 13'], defaultBrowserType: 'chromium' } },
  ],
});
