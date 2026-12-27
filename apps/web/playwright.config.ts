import path from "node:path";

import { defineConfig, devices } from "@playwright/test";

const webPort = Number(process.env.NWI_E2E_WEB_PORT || 3000);
const apiPort = Number(process.env.NWI_E2E_API_PORT || 8001);
const repoRoot = path.resolve(process.cwd(), "../..");
const python =
  process.env.NWI_E2E_PYTHON ||
  (process.platform === "win32"
    ? path.join(repoRoot, ".venv", "Scripts", "python.exe")
    : "python");
const fixtureScript = path.join(repoRoot, "scripts", "e2e_fixture_api.py");

export default defineConfig({
  testDir: "./e2e",
  outputDir: "test-results",
  timeout: 75_000,
  expect: { timeout: 20_000 },
  fullyParallel: false,
  workers: 1,
  retries: process.env.CI ? 1 : 0,
  reporter: [["list"], ["html", { open: "never", outputFolder: "playwright-report" }]],
  use: {
    baseURL: `http://127.0.0.1:${webPort}`,
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  projects: [
    {
      name: "chromium",
      use: { ...devices["Desktop Chrome"] },
    },
  ],
  webServer: [
    {
      command: `"${python}" "${fixtureScript}" --port ${apiPort}`,
      url: `http://127.0.0.1:${apiPort}/api/v1/health`,
      reuseExistingServer: !process.env.CI,
      timeout: 120_000,
      stdout: "ignore",
      stderr: "pipe",
    },
    {
      command: "node scripts/start-standalone.mjs",
      url: `http://127.0.0.1:${webPort}`,
      env: {
        ...process.env,
        NWI_API_INTERNAL_URL: `http://127.0.0.1:${apiPort}`,
        HOSTNAME: "127.0.0.1",
        PORT: String(webPort),
      },
      reuseExistingServer: !process.env.CI,
      timeout: 120_000,
    },
  ],
});
