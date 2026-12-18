import { expect, test, type Page, type WebSocketRoute } from "@playwright/test";

import { signedIn } from "./signedIn";

/**
 * Live Conversation page with a mocked voice engine. Chrome's fake microphone
 * provides audio; a mocked WebSocket server plays a scripted conversation.
 * These check the browser side (capture, playback, interruption, states),
 * not recognition or voice quality.
 */

const HEALTH = {
  status: "ok",
  vad: { ready: true, detail: "silero-vad-v6" },
  stt: { ready: true, detail: "small" },
  ai: { ready: true, detail: "qwen3.5:4b-q4_K_M" },
  tts: { ready: true, detail: "Qwen3-TTS-12Hz-0.6B-CustomVoice" },
  active_sessions: 0,
  max_sessions: 2,
  websocket_path: "/api/v1/realtime/ws",
  audio_format: "pcm_s16le, 16000 Hz, mono",
  settings: {
    end_silence_ms: 800, min_speech_ms: 250, pre_roll_ms: 300, max_utterance_s: 30, incomplete_wait_ms: 1200,
    semantic_endpointing: true, barge_in_min_ms: 300, response_delay_ms: 0, response_timeout_s: 30,
    silence_timeout_s: 10, max_reprompts: 1,
  },
  message: null,
};
const VOICES = {
  provider: "qwen3", model: "Qwen3-TTS-12Hz-0.6B-CustomVoice", default_voice: "aiden",
  voices: [
    { id: "aiden", label: "Aiden · American English · male", language: "en", accent: "american", gender: "male", description: "", accent_source: "card" },
    { id: "ryan", label: "Ryan · English · male", language: "en", accent: "unspecified", gender: "male", description: "", accent_source: null },
  ],
  controls: { speed: true, speed_range: [0.8, 1.25], pitch: false, expressiveness: false, streaming: false },
  formats: ["wav", "mp3", "pcm"],
  unavailable_profiles: [],
};

function wavBase64(seconds: number): string {
  const rate = 8000, n = Math.round(rate * seconds), buf = Buffer.alloc(44 + n * 2);
  buf.write("RIFF", 0); buf.writeUInt32LE(36 + n * 2, 4); buf.write("WAVEfmt ", 8);
  buf.writeUInt32LE(16, 16); buf.writeUInt16LE(1, 20); buf.writeUInt16LE(1, 22); buf.writeUInt32LE(rate, 24);
  buf.writeUInt32LE(rate * 2, 28); buf.writeUInt16LE(2, 32); buf.writeUInt16LE(16, 34); buf.write("data", 36);
  buf.writeUInt32LE(n * 2, 40);
  for (let i = 0; i < n; i++) buf.writeInt16LE(Math.round(3000 * Math.sin((2 * Math.PI * 220 * i) / rate)), 44 + i * 2);
  return buf.toString("base64");
}

type Server = {
  ws: () => WebSocketRoute;
  audioBytes: () => number;
  client: () => Record<string, unknown>[];
  started: Promise<void>;
};

async function mockEngine(page: Page, opts: { health?: object; healthStatus?: number } = {}): Promise<Server> {
  await signedIn(page);
  await page.route("**/api/realtime/health", (r) => r.fulfill({ status: opts.healthStatus ?? 200, json: opts.health ?? HEALTH }));
  await page.route("**/api/realtime/config", (r) => r.fulfill({ json: { websocket_url: "ws://voice.test/api/v1/realtime/ws", ticket: "once" } }));
  await page.route("**/api/tts/voices", (r) => r.fulfill({ json: VOICES }));
  let socket: WebSocketRoute | null = null;
  let bytes = 0;
  const fromClient: Record<string, unknown>[] = [];
  let resolveStarted: () => void = () => undefined;
  const started = new Promise<void>((res) => (resolveStarted = res));
  await page.routeWebSocket("ws://voice.test/api/v1/realtime/ws", (ws) => {
    socket = ws;
    ws.onMessage((m) => {
      if (typeof m !== "string") {
        bytes += m.length;
        return;
      }
      const msg = JSON.parse(m) as Record<string, unknown>;
      fromClient.push(msg);
      if (msg.type === "start") {
        ws.send(JSON.stringify({ type: "ready", session_id: "s1", conversation_id: null, tts_available: true, sample_rate: 16000, end_silence_ms: 800 }));
        ws.send(JSON.stringify({ type: "state", state: "listening", previous: "idle" }));
        resolveStarted();
      }
      if (msg.type === "stop") {
        ws.send(JSON.stringify({ type: "state", state: "idle", previous: "listening" }));
        ws.send(JSON.stringify({ type: "ended", reason: "client_stopped" }));
        ws.close({ code: 1000 });
      }
    });
  });
  return { ws: () => socket!, audioBytes: () => bytes, client: () => fromClient, started };
}

const send = (ws: WebSocketRoute, ...events: object[]) => events.forEach((e) => ws.send(JSON.stringify(e)));

function customerTurn(ws: WebSocketRoute, turn: number, text: string) {
  send(
    ws,
    { type: "speech_started" },
    { type: "state", state: "customer_speaking", previous: "listening" },
    { type: "speech_ended", speech_ms: 1400, duration_ms: 1900, reason: "silence" },
    { type: "state", state: "processing", previous: "customer_speaking" },
    { type: "transcript", turn, text, final: true, stt_ms: 310 },
  );
}

test("streams microphone audio and plays the agent's reply", async ({ page }) => {
  const server = await mockEngine(page);
  await page.goto("/conversation");
  await expect(page.getByTestId("engine-health")).toContainText("Speech detection");
  await page.getByRole("button", { name: "Start conversation" }).click();
  await server.started;
  await expect(page.getByTestId("engine-state")).toHaveAttribute("data-state", "listening");
  // The fake microphone's audio arrives as 16 kHz 16-bit PCM in 64 ms pieces.
  await expect.poll(() => server.audioBytes(), { timeout: 5000 }).toBeGreaterThan(2048 * 5);
  expect(server.audioBytes() % 2048).toBe(0);

  const ws = server.ws();
  customerTurn(ws, 1, "Hi, do you sell wireless headphones?");
  await expect(page.getByTestId("engine-state")).toHaveAttribute("data-state", "processing");
  send(
    ws,
    { type: "conversation", conversation_id: "c0ffee00-0000-4000-8000-000000000001" },
    { type: "ai_reply", turn: 1, text: "Yes, we do. Which colour would you like?", llm_ms: 820, conversation_id: "c0ffee00-0000-4000-8000-000000000001" },
    { type: "state", state: "ai_speaking", previous: "processing" },
    { type: "audio", turn: 1, seq: 1, text: "Yes, we do.", format: "wav", sample_rate: 8000, duration_s: 0.4, tts_ms: 5100, data: wavBase64(0.4) },
    { type: "turn_metrics", turn: 1, kind: "reply", stt_ms: 310, llm_ms: 820, tts_first_ms: 5100, response_ms: 6300, from_last_word_ms: 7100 },
  );
  await expect(page.getByTestId("customer-line")).toHaveText(/Hi, do you sell wireless headphones\?/);
  await expect(page.getByTestId("agent-line")).toContainText("Which colour would you like?");
  // The browser reports when it starts and finishes playing each sentence.
  await expect.poll(() => server.client().filter((m) => m.type === "playback").map((m) => `${m.event}:${m.seq}`)).toEqual([
    "started:1",
    "ended:1",
  ]);
  await expect(page.getByTestId("metrics")).toContainText("6.3 s");
  await expect(page.getByTestId("event-log")).toContainText("ai_reply");
  await expect(page.getByText("Open in AI Playground")).toBeVisible();

  await page.getByRole("button", { name: "End conversation" }).click();
  await expect(page.getByText("Conversation ended.")).toBeVisible();
  await expect(page.getByTestId("engine-state")).toHaveAttribute("data-state", "idle");
});

test("stops playback at once when the customer interrupts", async ({ page }) => {
  const server = await mockEngine(page);
  await page.goto("/conversation");
  await page.getByRole("button", { name: "Start conversation" }).click();
  await server.started;
  const ws = server.ws();
  customerTurn(ws, 1, "Tell me about your headphones.");
  send(
    ws,
    { type: "ai_reply", turn: 1, text: "We have two models. Both have noise cancelling.", llm_ms: 700, conversation_id: "c1" },
    { type: "state", state: "ai_speaking", previous: "processing" },
    { type: "audio", turn: 1, seq: 1, text: "We have two models.", format: "wav", sample_rate: 8000, duration_s: 3, tts_ms: 5000, data: wavBase64(3) },
  );
  await expect.poll(() => server.client().some((m) => m.type === "playback" && m.event === "started")).toBe(true);
  send(
    ws,
    { type: "state", state: "interrupted", previous: "ai_speaking" },
    { type: "stop_playback", turn: 1, reason: "barge_in" },
    { type: "state", state: "customer_speaking", previous: "interrupted" },
    { type: "speech_started" },
    // Audio of the old turn that arrives after the stop must not be played.
    { type: "audio", turn: 1, seq: 2, text: "Both have noise cancelling.", format: "wav", sample_rate: 8000, duration_s: 0.4, tts_ms: 4000, data: wavBase64(0.4) },
  );
  await expect(page.getByTestId("agent-line")).toContainText("interrupted");
  await expect(page.getByTestId("engine-state")).toHaveAttribute("data-state", "customer_speaking");
  await page.waitForTimeout(800);
  const playback = server.client().filter((m) => m.type === "playback");
  expect(playback.map((m) => `${m.event}:${m.seq}`)).toEqual(["started:1"]); // no "ended", nothing of seq 2
});

test("shows an unfinished sentence and a withdrawn reply", async ({ page }) => {
  const server = await mockEngine(page);
  await page.goto("/conversation");
  await page.getByRole("button", { name: "Start conversation" }).click();
  await server.started;
  const ws = server.ws();
  send(
    ws,
    { type: "speech_started" },
    { type: "state", state: "customer_speaking", previous: "listening" },
    { type: "speech_ended", speech_ms: 900, duration_ms: 1200, reason: "silence" },
    { type: "state", state: "processing", previous: "customer_speaking" },
    { type: "transcript", turn: 1, text: "I am looking for something with", final: false, stt_ms: 280 },
    { type: "waiting_for_more", turn: 1, wait_ms: 1200 },
    { type: "state", state: "listening", previous: "processing" },
  );
  await expect(page.getByTestId("customer-line")).toContainText("waiting for you to finish");
  customerTurn(ws, 2, "I need headphones.");
  send(ws, { type: "ai_reply", turn: 2, text: "Sure, what kind?", llm_ms: 600, conversation_id: "c2" });
  send(ws, { type: "turn_withdrawn", turn: 2, reason: "customer_resumed" }, { type: "state", state: "customer_speaking", previous: "processing" });
  await expect(page.getByTestId("agent-line")).toContainText("not said (you kept talking)");
  await expect(page.getByTestId("customer-line")).toHaveCount(0);
});

test("errors and silence are shown, and the session can end on its own", async ({ page }) => {
  const server = await mockEngine(page);
  await page.goto("/conversation");
  await page.getByRole("button", { name: "Start conversation" }).click();
  await server.started;
  const ws = server.ws();
  send(ws, { type: "error", code: "stt_transcription_failed", message: "Speech recognition failed.", turn: 1, recoverable: true });
  await expect(page.getByTestId("transcript").getByText("Speech recognition failed.")).toBeVisible();
  send(
    ws,
    { type: "state", state: "processing", previous: "listening" },
    { type: "audio", turn: 2, seq: 1, text: "Sorry, are you still there?", format: "wav", sample_rate: 8000, duration_s: 0.4, tts_ms: 4000, data: wavBase64(0.4) },
  );
  await expect(page.getByTestId("agent-line")).toContainText("check-in");
  send(ws, { type: "state", state: "idle", previous: "listening" }, { type: "ended", reason: "customer_silent" });
  ws.close({ code: 1000 });
  await expect(page.getByText("Ended: no answer after the check-in.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Start again" })).toBeEnabled();
});

test("unavailable engine disables starting", async ({ page }) => {
  await mockEngine(page, {
    healthStatus: 503,
    health: { ...HEALTH, status: "unavailable", stt: { ready: false, detail: "Speech model 'small' is not downloaded." }, message: "Voice conversations need: stt." },
  });
  await page.goto("/conversation");
  await expect(page.getByTestId("engine-health")).toContainText("Voice conversations need: stt.");
  await expect(page.getByRole("button", { name: "Start conversation" })).toBeDisabled();
});

test("denied microphone is explained", async ({ page }) => {
  await page.addInitScript(() => {
    navigator.mediaDevices.getUserMedia = () => Promise.reject(new DOMException("denied", "NotAllowedError"));
  });
  await mockEngine(page);
  await page.goto("/conversation");
  await page.getByRole("button", { name: "Start conversation" }).click();
  await expect(page.getByTestId("connection-error")).toHaveText("Microphone permission was denied.");
});
