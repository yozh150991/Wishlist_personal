import { defineConfig } from '@playwright/test';

// These suites exercise pure production functions: no browser, Vite, credentials
// or database. Keep the regular desktop/mobile E2E configuration unchanged.
export default defineConfig({
  testDir: './tests/e2e',
  testMatch: /(?:about-rules|after-event|android-app|backup|date-text|guest-path|items-view|notify-rules|outbox|photo-rules|price-history|qa-techniques|qa-data-integrity|safe-next|search|thresholds|transfer)\.spec\.ts$/,
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  retries: 0,
  workers: 4,
  reporter: [['list'], ['junit', { outputFile: 'test-results/logic.xml' }]],
});
