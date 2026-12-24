"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { Card } from "@/components/Card";
import { Icon } from "@/components/Icon";
import { StatusBadge } from "@/components/StatusBadge";
import { AIRequestError, PLAYGROUND_CONVERSATION_KEY, listConversations } from "@/lib/aiClient";
import { audioUrl, getTTSHealth, getVoices, speak, speakReply } from "@/lib/ttsClient";
import type { ChatResponse, Conversation, ResponseMode } from "@/types/ai";
import type { Accent, Gender, SynthesizeResponse, TTSFormat, TTSHealth, VoicesResponse } from "@/types/tts";

type Source = "text" | "ai";

const ACCENTS: { id: Accent; label: string }[] = [
  { id: "american", label: "American" },
  { id: "british", label: "British" },
  { id: "unspecified", label: "English (accent not stated)" },
];
const GENDERS: { id: Gender; label: string }[] = [
  { id: "male", label: "Male" },
  { id: "female", label: "Female" },
];

const fmtMs = (ms: number) => (ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toFixed(1)} s`);

export function VoicePlayground() {
  const [health, setHealth] = useState<TTSHealth | null>(null);
  const [voices, setVoices] = useState<VoicesResponse | null>(null);
  const [loadingStatus, setLoadingStatus] = useState(true);
  const [conversations, setConversations] = useState<Conversation[]>([]);

  const [source, setSource] = useState<Source>("text");
  const [text, setText] = useState("Hi, thanks for taking my call. Do you have a minute to talk about your order?");
  const [conversationId, setConversationId] = useState("");
  const [mode, setMode] = useState<ResponseMode>("phone");
  const [accent, setAccent] = useState<Accent | "any">("any");
  const [gender, setGender] = useState<Gender | "any">("any");
  const [voiceId, setVoiceId] = useState("");
  const [speed, setSpeed] = useState(1.0);
  const [format, setFormat] = useState<TTSFormat>("wav");

  const [busy, setBusy] = useState(false);
  const [elapsed, setElapsed] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<SynthesizeResponse | null>(null);
  const [reply, setReply] = useState<ChatResponse | null>(null);
  const [url, setUrl] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);

  const refresh = useCallback(async () => {
    setLoadingStatus(true);
    const [h, v, c] = await Promise.allSettled([getTTSHealth(), getVoices(), listConversations()]);
    setHealth(h.status === "fulfilled" ? h.value : null);
    if (v.status === "fulfilled") {
      setVoices(v.value);
      setVoiceId((cur) => cur || v.value.voices.find((x) => x.id === v.value.default_voice)?.id || v.value.voices[0]?.id || "");
    } else setVoices(null);
    setConversations(c.status === "fulfilled" ? c.value.items : []);
    setLoadingStatus(false);
  }, []);

  useEffect(() => {
    void refresh();
    return () => abortRef.current?.abort();
  }, [refresh]);

  useEffect(() => () => void (url && URL.revokeObjectURL(url)), [url]);

  useEffect(() => {
    if (!busy) return;
    const started = Date.now();
    const t = setInterval(() => setElapsed((Date.now() - started) / 1000), 250);
    return () => clearInterval(t);
  }, [busy]);

  const all = useMemo(() => voices?.voices ?? [], [voices]);
  const filtered = all.filter((v) => (accent === "any" || v.accent === accent) && (gender === "any" || v.gender === gender));
  const hasAccent = (a: Accent) => all.some((v) => v.accent === a);
  const hasGender = (g: Gender) => all.some((v) => v.gender === g);

  useEffect(() => {
    if (filtered.length && !filtered.some((v) => v.id === voiceId)) setVoiceId(filtered[0].id);
  }, [filtered, voiceId]);

  const ready = health?.ready ?? false;
  const maxChars = health?.max_text_chars ?? 1000;
  const canRun = ready && !busy && !!voiceId && text.trim().length > 0 && (source === "ai" || text.length <= maxChars);

  async function run() {
    if (!canRun) return;
    setBusy(true);
    setElapsed(0);
    setError(null);
    setResult(null);
    setReply(null);
    if (url) URL.revokeObjectURL(url);
    setUrl(null);
    const controller = new AbortController();
    abortRef.current = controller;
    try {
      let speech: SynthesizeResponse | null;
      if (source === "text") {
        speech = await speak({ text, voice: voiceId, speed, format, signal: controller.signal });
      } else {
        const res = await speakReply({
          message: text,
          conversationId: conversationId || null,
          mode,
          voice: voiceId,
          speed,
          format,
          signal: controller.signal,
        });
        setReply(res.chat);
        setConversationId(res.chat.conversation_id);
        void listConversations().then((c) => setConversations(c.items), () => undefined);
        speech = res.speech;
        if (res.tts_error) setError(`The AI replied, but speech generation failed: ${res.tts_error.message}`);
      }
      if (speech) {
        setResult(speech);
        setUrl(audioUrl(speech.audio.audio_base64, speech.audio.mime_type));
      }
    } catch (e) {
      if (!(e instanceof DOMException && e.name === "AbortError")) {
        setError(e instanceof AIRequestError ? e.message : "Something went wrong. Please try again.");
      }
    } finally {
      setBusy(false);
      abortRef.current = null;
    }
  }

  const state = health ? (health.ready ? "ok" : "error") : loadingStatus ? "checking" : "unknown";
  const select = "w-full rounded-md border border-slate-300 bg-surface px-2 py-1.5 text-sm";

  return (
    <div className="grid gap-6 xl:grid-cols-[minmax(0,28rem)_minmax(0,1fr)]">
      <Card title="Speech settings">
        <div className="space-y-5">
          <div className="flex min-w-0 flex-col gap-1" data-testid="tts-model-status">
            <div className="flex flex-wrap items-center gap-2">
              <span className="truncate font-mono text-sm font-medium text-slate-900">{health?.model ?? "Voice model"}</span>
              <StatusBadge state={state} />
              {health?.ready && (
                <span className="text-xs text-slate-500">
                  {health.model_loaded ? `loaded · ${health.device} · ${health.dtype}` : "loads on first use (can take ~15 s)"}
                </span>
              )}
              <button
                type="button"
                onClick={() => void refresh()}
                className="ml-auto rounded p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-600"
                aria-label="Refresh TTS model status"
              >
                <Icon name="refresh" className="h-4 w-4" />
              </button>
            </div>
            {health && !health.ready && health.message && <p className="text-xs text-red-600">{health.message}</p>}
            {!health && !loadingStatus && (
              <p className="text-xs text-red-600">Could not read the voice model status from the backend.</p>
            )}
          </div>

          <div className="inline-flex rounded-md border border-slate-200 p-0.5 text-sm" role="tablist">
            {(["text", "ai"] as const).map((s) => (
              <button
                key={s}
                type="button"
                role="tab"
                aria-selected={source === s}
                onClick={() => setSource(s)}
                className={`rounded px-3 py-1 ${source === s ? "bg-brand-600 text-white" : "text-slate-600 hover:bg-slate-50"}`}
              >
                {s === "text" ? "Speak my text" : "Speak the AI reply"}
              </button>
            ))}
          </div>

          <label className="block text-sm">
            <span className="mb-1 block font-medium text-slate-700">
              {source === "text" ? "Text to speak" : "What the customer says"}
            </span>
            <textarea
              aria-label={source === "text" ? "Text to speak" : "Customer message"}
              value={text}
              onChange={(e) => setText(e.target.value)}
              rows={4}
              className="w-full rounded-md border border-slate-300 px-3 py-2 text-sm"
            />
            {source === "text" && (
              <span className={`text-xs ${text.length > maxChars ? "text-red-600" : "text-slate-400"}`}>
                {text.length} / {maxChars}
              </span>
            )}
          </label>

          {source === "ai" && (
            <div className="grid gap-4 sm:grid-cols-2">
              <label className="text-sm">
                <span className="mb-1 block font-medium text-slate-700">AI conversation</span>
                <select value={conversationId} onChange={(e) => setConversationId(e.target.value)} className={select}>
                  <option value="">New conversation</option>
                  {conversations.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.message_count} messages · {(c.title ?? "Untitled").slice(0, 40)}
                    </option>
                  ))}
                </select>
              </label>
              {!conversationId && (
                <label className="text-sm">
                  <span className="mb-1 block font-medium text-slate-700">Mode</span>
                  <select value={mode} onChange={(e) => setMode(e.target.value as ResponseMode)} className={select}>
                    <option value="phone">Phone</option>
                    <option value="chat">Chat</option>
                  </select>
                </label>
              )}
            </div>
          )}

          <div className="grid gap-4 sm:grid-cols-2">
            <label className="text-sm">
              <span className="mb-1 block font-medium text-slate-700">Accent</span>
              <select value={accent} onChange={(e) => setAccent(e.target.value as Accent | "any")} className={select}>
                <option value="any">Any</option>
                {ACCENTS.map((a) => (
                  <option key={a.id} value={a.id} disabled={!hasAccent(a.id)}>
                    {a.label}
                    {!hasAccent(a.id) ? " — not available" : ""}
                  </option>
                ))}
              </select>
            </label>
            <label className="text-sm">
              <span className="mb-1 block font-medium text-slate-700">Gender</span>
              <select value={gender} onChange={(e) => setGender(e.target.value as Gender | "any")} className={select}>
                <option value="any">Any</option>
                {GENDERS.map((g) => (
                  <option key={g.id} value={g.id} disabled={!hasGender(g.id)}>
                    {g.label}
                    {!hasGender(g.id) ? " — not available" : ""}
                  </option>
                ))}
              </select>
            </label>
          </div>

          <label className="block text-sm">
            <span className="mb-1 block font-medium text-slate-700">Voice</span>
            <select
              aria-label="Voice"
              value={voiceId}
              onChange={(e) => setVoiceId(e.target.value)}
              className={select}
              disabled={!filtered.length}
            >
              {filtered.map((v) => (
                <option key={v.id} value={v.id}>
                  {v.label}
                </option>
              ))}
            </select>
            {voices && voices.unavailable_profiles.length > 0 && (
              <span className="mt-1 block text-xs text-slate-500" data-testid="tts-unavailable">
                Not available with {voices.model}: {voices.unavailable_profiles.join(", ")}.
              </span>
            )}
          </label>

          <div className="grid gap-4 sm:grid-cols-2">
            <label className="text-sm">
              <span className="mb-1 flex justify-between font-medium text-slate-700">
                Speed <span className="font-mono text-slate-500">{speed.toFixed(2)}×</span>
              </span>
              <input
                type="range"
                aria-label="Speed"
                min={voices?.controls.speed_range[0] ?? 0.8}
                max={voices?.controls.speed_range[1] ?? 1.25}
                step={0.05}
                value={speed}
                disabled={voices ? !voices.controls.speed : false}
                onChange={(e) => setSpeed(Number(e.target.value))}
                className="w-full"
              />
            </label>
            <label className="text-sm">
              <span className="mb-1 block font-medium text-slate-700">Format</span>
              <select value={format} onChange={(e) => setFormat(e.target.value as TTSFormat)} className={select}>
                <option value="wav">WAV</option>
                <option value="mp3">MP3</option>
              </select>
            </label>
          </div>

          <div className="flex gap-2">
            <button
              type="button"
              onClick={() => void run()}
              disabled={!canRun}
              className="inline-flex flex-1 items-center justify-center gap-2 rounded-md bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-500 disabled:cursor-not-allowed disabled:bg-slate-300"
            >
              {busy && <span className="h-4 w-4 animate-spin rounded-full border-2 border-white/40 border-t-white" />}
              {busy ? `Generating… ${elapsed.toFixed(0)} s` : "Generate speech"}
            </button>
            {busy && (
              <button
                type="button"
                onClick={() => abortRef.current?.abort()}
                className="rounded-md border border-slate-300 px-3 py-2 text-sm text-slate-700 hover:bg-slate-50"
              >
                Cancel
              </button>
            )}
          </div>
        </div>
      </Card>

      <Card title="Result">
        {error && (
          <div data-testid="tts-error" className="mb-4 rounded-md border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700">
            {error}
          </div>
        )}
        {busy && (
          <div data-testid="tts-loading" className="flex items-center gap-3 py-10 text-sm text-slate-500">
            <span className="h-5 w-5 animate-spin rounded-full border-2 border-slate-300 border-t-indigo-600" />
            {source === "ai" ? "Getting the AI reply and generating speech…" : "Generating speech…"} On CPU this takes several
            seconds per second of audio.
          </div>
        )}
        {!busy && !result && !reply && !error && (
          <p className="py-10 text-center text-sm text-slate-500">Choose a voice and press Generate speech.</p>
        )}
        {!busy && reply && (
          <div className="mb-5" data-testid="tts-ai-reply">
            <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-500">AI reply</h3>
            <p className="rounded-lg bg-slate-100 px-3 py-2 text-sm text-slate-900">{reply.reply.content}</p>
            <p className="mt-1 text-xs text-slate-500">
              {reply.model} · {fmtMs(reply.latency.total_ms)} ·{" "}
              <Link
                href="/playground"
                onClick={() => localStorage.setItem(PLAYGROUND_CONVERSATION_KEY, reply.conversation_id)}
                className="text-indigo-600 hover:text-indigo-500"
              >
                open in AI Playground
              </Link>
            </p>
          </div>
        )}
        {!busy && result && url && (
          <div className="space-y-5" data-testid="tts-result">
            <audio controls src={url} className="w-full" data-testid="tts-audio" />
            <a
              href={url}
              download={`speech-${result.voice.id}.${result.audio.format}`}
              className="inline-flex items-center gap-2 rounded-md border border-slate-300 px-3 py-1.5 text-sm text-slate-700 hover:bg-slate-50"
            >
              <Icon name="download" className="h-4 w-4" />
              Download {result.audio.format.toUpperCase()}
            </a>
            <dl className="grid grid-cols-2 gap-x-6 gap-y-3 text-sm sm:grid-cols-3" data-testid="tts-stats">
              {[
                ["Audio duration", `${result.audio.duration_s.toFixed(2)} s`],
                ["Processing time", fmtMs(result.timing.processing_ms)],
                ["Real-time factor", result.timing.real_time_factor != null ? `${result.timing.real_time_factor.toFixed(2)}×` : "—"],
                ["Voice", result.voice.label],
                ["Speed", `${result.speed.toFixed(2)}×`],
                ["Model", `${result.model} · ${result.device ?? "?"}`],
              ].map(([k, v]) => (
                <div key={k} className="min-w-0">
                  <dt className="text-xs text-slate-500">{k}</dt>
                  <dd className="truncate font-medium text-slate-900">{v}</dd>
                </div>
              ))}
            </dl>
            <p className="text-xs text-slate-500">
              Spoken text: <span className="text-slate-700">{result.text}</span>
            </p>
          </div>
        )}
      </Card>
    </div>
  );
}
