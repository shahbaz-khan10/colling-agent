import { defineConfig, devices } from "@playwright/test";

/**
 * Browser tests for the dashboard. The backend is mocked per test with
 * `page.route`, so only the frontend has to be running:
 *   npm run dev            (or the Docker stack)
 *   npm run test:e2e       (E2E_BASE_URL defaults to http://localhost:3000)
 * Uses the locally installed Google Chrome; no browser download needed.
 */
// Chrome's fake microphone (a beep) stands in for a real one, without a permission prompt.
// E2E_FAKE_AUDIO_FILE plays a WAV file as the microphone instead (real end-to-end runs).
const fakeAudio = process.env.E2E_FAKE_AUDIO_FILE;
const browser = {
  channel: process.env.E2E_BROWSER_CHANNEL ?? "chrome",
  permissions: ["microphone"],
  launchOptions: {
    args: [
      "--use-fake-device-for-media-stream",
      "--use-fake-ui-for-media-stream",
      ...(fakeAudio ? [`--use-file-for-fake-audio-capture=${fakeAudio}`] : []),
    ],
  },
};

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
    { name: "desktop", use: { ...devices["Desktop Chrome"], ...browser } },
    { name: "mobile", use: { ...devices["Pixel 7"], ...browser } },
  ],
});
