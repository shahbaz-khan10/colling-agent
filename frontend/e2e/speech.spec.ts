import { expect, test, type Page, type Route } from "@playwright/test";

import { signedIn } from "./signedIn";

/**
 * Speech-to-Text page: loading, success and error states with a mocked
 * backend. These check the UI, not transcription accuracy.
 */

const HEALTH_OK = {
  status: "ok", ready: true, provider: "faster_whisper", model: "small", model_available: true,
  model_loaded: true, device_requested: "auto", device: "cpu", compute_type: "int8", language: "en",
  vad_filter: true, max_file_mb: 25, max_duration_seconds: 600, message: null,
};
const MODELS = {
  provider: "faster_whisper", configured_model: "small", configured_model_available: true,
  supported_models: ["tiny", "small"], download_command: "python -m app.stt.download small",
  supported_formats: [
    { id: "wav", label: "WAV", extensions: [".wav"] },
    { id: "mp3", label: "MP3", extensions: [".mp3"] },
  ],
};
const TRANSCRIPT = {
  transcription: {
    text: "Hello, I would like to know about your headphones.", no_speech: false, has_low_confidence: true,
    language: "en", language_probability: 0.98, audio_duration_s: 4.2, speech_duration_s: 3.9,
    processing_ms: 812, total_ms: 860, model: "small", device: "cpu", compute_type: "int8", detected_format: "wav",
    segments: [
      { start: 0, end: 2.1, text: "Hello, I would like", avg_logprob: -0.2, no_speech_prob: 0.01, low_confidence: false },
      { start: 2.1, end: 4.2, text: "to know about your headphones.", avg_logprob: -1.3, no_speech_prob: 0.1, low_confidence: true },
    ],
  },
  ai_requested: false, ai_response: null, ai_skipped_reason: null, ai_error: null,
};
const WAV = { name: "clip.wav", mimeType: "audio/wav", buffer: Buffer.from("RIFF0000WAVEfmt ") };

async function mockBackend(page: Page, opts: { health?: object; transcribe?: (route: Route) => Promise<void> } = {}) {
  await signedIn(page);
  await page.route("**/api/stt/health", (r) =>
    r.fulfill({ status: (opts.health as { ready?: boolean })?.ready === false ? 503 : 200, json: opts.health ?? HEALTH_OK }),
  );
  await page.route("**/api/stt/models", (r) => r.fulfill({ json: MODELS }));
  await page.route("**/api/ai/conversations?*", (r) => r.fulfill({ json: { items: [], total: 0 } }));
  if (opts.transcribe) await page.route("**/api/stt/transcribe", opts.transcribe);
}

test("shows model status and supported formats", async ({ page }) => {
  await mockBackend(page);
  await page.goto("/speech");
  await expect(page.getByTestId("stt-model-status")).toContainText("small");
  await expect(page.getByTestId("stt-model-status")).toContainText("loaded · cpu · int8");
  await expect(page.getByTestId("stt-formats")).toContainText("WAV, MP3");
  await expect(page.getByTestId("stt-formats")).toContainText("25 MB");
  await expect(page.getByRole("button", { name: "Transcribe" })).toBeDisabled(); // no file yet
});

test("loading then success", async ({ page }) => {
  let release!: () => void;
  const gate = new Promise<void>((r) => (release = r));
  let sentLanguage: string | null = null;
  await mockBackend(page, {
    transcribe: async (route) => {
      sentLanguage = /name="language"\r\n\r\n([^\r]*)/.exec(route.request().postData() ?? "")?.[1] ?? null;
      await gate;
      await route.fulfill({ json: TRANSCRIPT });
    },
  });
  await page.goto("/speech");
  await page.getByLabel("Audio file").setInputFiles(WAV);
  await expect(page.getByTestId("stt-file-name")).toContainText("clip.wav");
  await page.getByRole("button", { name: "Transcribe" }).click();

  await expect(page.getByTestId("stt-loading")).toBeVisible();
  await expect(page.getByRole("button", { name: "Transcribing…" })).toBeDisabled();
  release();

  await expect(page.getByTestId("stt-transcript")).toHaveText(TRANSCRIPT.transcription.text);
  await expect(page.getByTestId("stt-stats")).toContainText("en (98%)");
  await expect(page.getByTestId("stt-stats")).toContainText("4.2 s");
  await expect(page.getByTestId("stt-stats")).toContainText("812 ms");
  await expect(page.getByText("Parts of this audio were unclear")).toBeVisible();
  await expect(page.getByTestId("stt-loading")).toHaveCount(0);
  expect(sentLanguage).toBe("");
});

test("server error is shown", async ({ page }) => {
  await mockBackend(page, {
    transcribe: (route) =>
      route.fulfill({
        status: 422,
        json: { error: { code: "invalid_audio", message: "The file could not be read as audio. It may be damaged.", request_id: "x" } },
      }),
  });
  await page.goto("/speech");
  await page.getByLabel("Audio file").setInputFiles(WAV);
  await page.getByRole("button", { name: "Transcribe" }).click();
  await expect(page.getByTestId("stt-error")).toHaveText("The file could not be read as audio. It may be damaged.");
  await expect(page.getByTestId("stt-result")).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Transcribe" })).toBeEnabled(); // can retry
});

test("unsupported file type is rejected before upload", async ({ page }) => {
  let uploads = 0;
  await mockBackend(page, { transcribe: async (route) => { uploads++; await route.abort(); } });
  await page.goto("/speech");
  await expect(page.getByTestId("stt-formats")).toContainText("WAV, MP3");
  await page.getByLabel("Audio file").setInputFiles({ name: "notes.txt", mimeType: "text/plain", buffer: Buffer.from("hi") });
  await expect(page.getByTestId("stt-error")).toContainText("'.txt' are not supported");
  await expect(page.getByRole("button", { name: "Transcribe" })).toBeDisabled();
  expect(uploads).toBe(0);
});

test("missing model disables transcription and shows the setup message", async ({ page }) => {
  await mockBackend(page, {
    health: { ...HEALTH_OK, status: "unavailable", ready: false, model_available: false, model_loaded: false, device: null,
      message: "Speech model 'small' is not downloaded. From the backend folder run 'python -m app.stt.download small'" },
  });
  await page.goto("/speech");
  await expect(page.getByTestId("stt-model-status")).toContainText("python -m app.stt.download small");
  await page.getByLabel("Audio file").setInputFiles(WAV);
  await expect(page.getByRole("button", { name: "Transcribe" })).toBeDisabled();
});

test("transcript can be sent to the AI conversation", async ({ page }) => {
  await mockBackend(page, { transcribe: (route) => route.fulfill({ json: TRANSCRIPT }) });
  let chatBody: Record<string, unknown> | null = null;
  await page.route("**/api/ai/chat", async (route) => {
    chatBody = route.request().postDataJSON();
    await route.fulfill({
      json: {
        conversation_id: "11111111-1111-1111-1111-111111111111",
        user_message: { id: "u", content: TRANSCRIPT.transcription.text },
        reply: { id: "a", content: "Sure! Are you after wireless or wired?" },
        model: "qwen3.5:4b-q4_K_M", usage: null,
        latency: { total_ms: 640, model_ms: 600, first_token_ms: null },
        guardrails: { triggered: false, rules: [], truncated: false },
      },
    });
  });
  await page.goto("/speech");
  await page.getByLabel("Audio file").setInputFiles(WAV);
  await page.getByRole("button", { name: "Transcribe" }).click();
  await page.getByRole("button", { name: "Send to AI Playground" }).click();
  await expect(page.getByTestId("stt-ai-reply")).toContainText("Are you after wireless or wired?");
  expect(chatBody).toMatchObject({ message: TRANSCRIPT.transcription.text, channel: "playground", stream: false });
  await page.getByRole("link", { name: /Open this conversation/ }).click();
  await expect(page).toHaveURL(/\/playground$/);
  expect(await page.evaluate(() => localStorage.getItem("ai-playground:conversation"))).toBe(
    "11111111-1111-1111-1111-111111111111",
  );
});
