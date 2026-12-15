import { defineConfig, devices } from "@playwright/test";

/**
 * Browser tests for the dashboard. The backend is mocked per test with
 * `page.route`, so only the frontend has to be running:
 *   npm run dev            (or the Docker stack)
 *   npm run test:e2e       (E2E_BASE_URL defaults to http://localhost:3000)
 * Uses the locally installed Google Chrome; no browser download needed.
 */
export default defineConfig({
  testDir: "./e2e",
  timeout: 30_000,
  reporter: "list",
  use: {
    baseURL: process.env.E2E_BASE_URL ?? "http://localhost:3000",
    channel: process.env.E2E_BROWSER_CHANNEL ?? "chrome",
    trace: "off",
  },
  projects: [
    { name: "desktop", use: { ...devices["Desktop Chrome"], channel: process.env.E2E_BROWSER_CHANNEL ?? "chrome" } },
    { name: "mobile", use: { ...devices["Pixel 7"], channel: process.env.E2E_BROWSER_CHANNEL ?? "chrome" } },
  ],
});
