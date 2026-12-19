import { defineConfig } from "@playwright/test";

// End-to-end tests: the built client (npm run build) served by netloom.py
// on a throwaway copy of samples/rc_led, driven in Google Chrome.
//   npm run build && npm run e2e
const PORT = Number(process.env.E2E_PORT || 8811);

export default defineConfig({
  testDir: "e2e",
  testMatch: /.*\.e2e\.ts/,
  workers: 1, // one server, one project on disk
  fullyParallel: false,
  timeout: 60_000,
  expect: { timeout: 10_000 },
  reporter: [["list"]],
  use: {
    baseURL: `http://127.0.0.1:${PORT}`,
    channel: process.env.E2E_CHANNEL || "chrome",
    headless: true,
    viewport: { width: 1440, height: 900 },
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  outputDir: "e2e-results",
  webServer: {
    command: `python3 e2e/serve.py ${PORT}`,
    url: `http://127.0.0.1:${PORT}/api/v1/project`,
    reuseExistingServer: false,
    timeout: 30_000,
  },
});
