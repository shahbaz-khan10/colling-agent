import { expect, test, type Page, type Route } from "@playwright/test";

import { signedIn } from "./signedIn";

/**
 * Text-to-Speech page: loading, success and error states with a mocked
 * backend. These check the UI, not how the generated voice sounds.
 */

const HEALTH_OK = {
  status: "ok", ready: true, provider: "qwen3", model: "Qwen3-TTS-12Hz-0.6B-CustomVoice", model_available: true,
  model_loaded: true, device_requested: "auto", device: "cpu", dtype: "bfloat16", sample_rate: 24000, voices: 2,
  streaming: false, max_text_chars: 1000, message: null,
};
const VOICES = {
  provider: "qwen3", model: "Qwen3-TTS-12Hz-0.6B-CustomVoice", default_voice: "aiden",
  voices: [
    { id: "aiden", label: "Aiden · American English · male", language: "en", accent: "american", gender: "male",
      description: "Sunny American male voice.", accent_source: "Qwen3-TTS model card" },
    { id: "ryan", label: "Ryan · English · male", language: "en", accent: "unspecified", gender: "male",
      description: "Dynamic male voice.", accent_source: null },
  ],
  controls: { speed: true, speed_range: [0.8, 1.25], pitch: false, expressiveness: false, streaming: false },
  formats: ["wav", "mp3", "pcm"],
  unavailable_profiles: ["american female", "british male", "british female"],
};

// A real, tiny WAV (0.1 s of silence) so the <audio> element can load it.
function wavBase64(): string {
  const rate = 8000, n = 800, buf = Buffer.alloc(44 + n * 2);
  buf.write("RIFF", 0); buf.writeUInt32LE(36 + n * 2, 4); buf.write("WAVEfmt ", 8);
  buf.writeUInt32LE(16, 16); buf.writeUInt16LE(1, 20); buf.writeUInt16LE(1, 22); buf.writeUInt32LE(rate, 24);
  buf.writeUInt32LE(rate * 2, 28); buf.writeUInt16LE(2, 32); buf.writeUInt16LE(16, 34); buf.write("data", 36);
  buf.writeUInt32LE(n * 2, 40);
  return buf.toString("base64");
}

const SPEECH = {
  audio: { format: "wav", mime_type: "audio/wav", sample_rate: 8000, duration_s: 3.42, size_bytes: 1644, audio_base64: wavBase64() },
  text: "Hi, thanks for taking my call.", voice: VOICES.voices[0], language: "en", speed: 1, chunks: 1,
  timing: { processing_ms: 9120, model_ms: 9000, first_chunk_ms: null, real_time_factor: 2.67 },
  provider: "qwen3", model: "Qwen3-TTS-12Hz-0.6B-CustomVoice", device: "cpu",
};

async function mockBackend(page: Page, opts: { health?: object; synthesize?: (r: Route) => Promise<void> } = {}) {
  await signedIn(page);
  await page.route("**/api/tts/health", (r) =>
    r.fulfill({ status: (opts.health as { ready?: boolean })?.ready === false ? 503 : 200, json: opts.health ?? HEALTH_OK }),
  );
  await page.route("**/api/tts/voices", (r) => r.fulfill({ json: VOICES }));
  await page.route("**/api/ai/conversations?*", (r) => r.fulfill({ json: { items: [], total: 0 } }));
  if (opts.synthesize) await page.route("**/api/tts/synthesize", opts.synthesize);
}

test("shows model status, real voices and what is not available", async ({ page }) => {
  await mockBackend(page);
  await page.goto("/voice");
  await expect(page.getByTestId("tts-model-status")).toContainText("loaded · cpu · bfloat16");
  await expect(page.getByLabel("Voice")).toHaveValue("aiden");
  await expect(page.getByTestId("tts-unavailable")).toContainText("british female");
  await expect(page.locator("option", { hasText: "British — not available" })).toBeDisabled();
  await expect(page.locator("option", { hasText: "Female — not available" })).toBeDisabled();
});

test("loading then playable audio with download and timings", async ({ page }) => {
  let release!: () => void;
  const gate = new Promise<void>((r) => (release = r));
  let sent: Record<string, unknown> | null = null;
  await mockBackend(page, {
    synthesize: async (route) => {
      sent = route.request().postDataJSON();
      await gate;
      await route.fulfill({ json: SPEECH });
    },
  });
  await page.goto("/voice");
  await expect(page.getByLabel("Voice")).toHaveValue("aiden");
  await page.getByLabel("Voice").selectOption("ryan");
  await page.getByLabel("Speed").fill("1.1");
  await page.getByRole("button", { name: "Generate speech" }).click();

  await expect(page.getByTestId("tts-loading")).toBeVisible();
  await expect(page.getByRole("button", { name: /Generating/ })).toBeDisabled();
  release();

  await expect(page.getByTestId("tts-audio")).toHaveAttribute("src", /^blob:/);
  await expect(page.getByRole("link", { name: "Download WAV" })).toHaveAttribute("download", "speech-aiden.wav");
  await expect(page.getByTestId("tts-stats")).toContainText("3.42 s");
  await expect(page.getByTestId("tts-stats")).toContainText("9.1 s");
  await expect(page.getByTestId("tts-stats")).toContainText("2.67×");
  expect(sent).toMatchObject({ voice: "ryan", speed: 1.1, format: "wav" });
});

test("server error is shown and generation can be retried", async ({ page }) => {
  await mockBackend(page, {
    synthesize: (route) =>
      route.fulfill({
        status: 504,
        json: { error: { code: "tts_timeout", message: "Speech generation took longer than 180 s.", request_id: "x" } },
      }),
  });
  await page.goto("/voice");
  await expect(page.getByLabel("Voice")).toHaveValue("aiden");
  await page.getByRole("button", { name: "Generate speech" }).click();
  await expect(page.getByTestId("tts-error")).toHaveText("Speech generation took longer than 180 s.");
  await expect(page.getByTestId("tts-result")).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Generate speech" })).toBeEnabled();
});

test("missing model disables generation and shows setup message", async ({ page }) => {
  await mockBackend(page, {
    health: { ...HEALTH_OK, status: "unavailable", ready: false, model_available: false, model_loaded: false,
      device: null, dtype: null, message: "Speech model 'Qwen3-TTS-12Hz-0.6B-CustomVoice' is not downloaded. Run 'python -m app.tts.download'" },
  });
  await page.goto("/voice");
  await expect(page.getByTestId("tts-model-status")).toContainText("python -m app.tts.download");
  await expect(page.getByRole("button", { name: "Generate speech" })).toBeDisabled();
});

test("empty text cannot be sent", async ({ page }) => {
  await mockBackend(page);
  await page.goto("/voice");
  await expect(page.getByLabel("Voice")).toHaveValue("aiden");
  await page.getByLabel("Text to speak").fill("   ");
  await expect(page.getByRole("button", { name: "Generate speech" })).toBeDisabled();
});

test("AI reply mode shows the reply text and its audio", async ({ page }) => {
  await mockBackend(page);
  let body: Record<string, unknown> | null = null;
  await page.route("**/api/tts/chat", async (route) => {
    body = route.request().postDataJSON();
    await route.fulfill({
      json: {
        chat: {
          conversation_id: "22222222-2222-2222-2222-222222222222",
          user_message: { id: "u", content: "Do you have it in black?" },
          reply: { id: "a", content: "I will check that for you. Which size do you need?" },
          model: "qwen3.5:4b-q4_K_M", usage: null,
          latency: { total_ms: 700, model_ms: 650, first_token_ms: null },
          guardrails: { triggered: false, rules: [], truncated: false },
        },
        speech: SPEECH, tts_error: null,
      },
    });
  });
  await page.goto("/voice");
  await expect(page.getByLabel("Voice")).toHaveValue("aiden");
  await page.getByRole("tab", { name: "Speak the AI reply" }).click();
  await page.getByLabel("Customer message").fill("Do you have it in black?");
  await page.getByRole("button", { name: "Generate speech" }).click();
  await expect(page.getByTestId("tts-ai-reply")).toContainText("Which size do you need?");
  await expect(page.getByTestId("tts-audio")).toHaveAttribute("src", /^blob:/);
  expect(body).toMatchObject({ message: "Do you have it in black?", voice: "aiden", channel: "playground" });
});
