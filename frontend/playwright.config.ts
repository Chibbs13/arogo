import { defineConfig } from '@playwright/test';

export default defineConfig({
  testDir: './tests', testMatch: '**/*.spec.ts', testIgnore: '**/*.live.spec.ts',
  fullyParallel: false, workers: 1, retries: 0, timeout: 45000,
  reporter: [['list']],
  use: { browserName: 'chromium', viewport: { width: 1360, height: 900 },
    colorScheme: 'light', trace: 'retain-on-failure', screenshot: 'only-on-failure',
    channel: process.platform === 'win32' ? 'msedge' : undefined },
});
