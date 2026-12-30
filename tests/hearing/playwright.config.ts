import { defineConfig } from "@playwright/test";

/** One hearing from the linked folder to the approved record, against the real API, worker and scheduler. Build the web app first.
 *  SHOTS=/some/folder keeps a picture of every step. */
export default defineConfig({
  testDir: ".", timeout: 150_000, expect: { timeout: Number(process.env.WAIT ?? 45_000) }, retries: 0, workers: 1, fullyParallel: false, reporter: [["list"]],
  outputDir: "../../test-results/hearing",
  use: { actionTimeout: 15_000, baseURL: "http://localhost:5181", locale: "en-GB", timezoneId: "America/New_York", viewport: { width: 1440, height: 1000 }, trace: "retain-on-failure", storageState: "tests/hearing/.state.json", deviceScaleFactor: process.env.SHOTS ? 2 : 1 },
  webServer: { command: "bash tests/hearing/serve.sh", cwd: "../..", url: "http://localhost:5181/api/v1/health/live", reuseExistingServer: !process.env.CI, timeout: 90_000, gracefulShutdown: { signal: "SIGTERM", timeout: 5000 }, stdout: "ignore" },
});
