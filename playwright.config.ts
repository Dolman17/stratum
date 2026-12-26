import { defineConfig } from "@playwright/test";

/** Runs the real API, worker and built web app against a throwaway database with synthetic data. Build the web app first. */
export default defineConfig({
  testDir: "tests/e2e",
  timeout: 30_000,
  expect: { timeout: 8000 },
  retries: 0,
  fullyParallel: true, workers: process.env.CI ? 2 : 3,
  reporter: [["list"]],
  use: { baseURL: "http://localhost:5180", locale: "en-GB", timezoneId: "America/New_York", viewport: { width: 1440, height: 900 }, trace: "retain-on-failure" },
  webServer: { command: "bash tests/e2e/serve.sh", url: "http://localhost:5180/api/v1/health/live", reuseExistingServer: !process.env.CI, timeout: 60_000, gracefulShutdown: { signal: "SIGTERM", timeout: 5000 }, stdout: "ignore" },
  projects: [
    { name: "setup", testMatch: /auth\.setup\.ts/ },
    { name: "app", testMatch: /.*\.spec\.ts/, dependencies: ["setup"], use: { storageState: "tests/e2e/.state.json" } },
  ],
});
