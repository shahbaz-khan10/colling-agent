"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";

import { Card } from "@/components/Card";
import { Icon } from "@/components/Icon";
import { StatusBadge } from "@/components/StatusBadge";
import {
  AIRequestError,
  PLAYGROUND_CONVERSATION_KEY,
  listConversations,
  sendMessage,
} from "@/lib/aiClient";
import { getSTTHealth, getSTTModels, transcribe } from "@/lib/sttClient";
import type { ChatResponse, Conversation, ResponseMode } from "@/types/ai";
import type { STTHealth, STTModels, TranscribeResponse } from "@/types/stt";

const NEW_CONVERSATION = "";

function fmtSeconds(s: number): string {
  if (s < 60) return `${s.toFixed(1)} s`;
  const m = Math.floor(s / 60);
  return `${m}:${Math.round(s % 60).toString().padStart(2, "0")} min`;
}

function fmtMs(ms: number): string {
  return ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toFixed(2)} s`;
}

function stamp(s: number): string {
  const m = Math.floor(s / 60);
  return `${m}:${(s % 60).toFixed(1).padStart(4, "0")}`;
}

function errorText(e: unknown): string {
  if (e instanceof AIRequestError) return e.message;
  return "Something went wrong. Please try again.";
}

export function SpeechPlayground() {
  const [health, setHealth] = useState<STTHealth | null>(null);
  const [models, setModels] = useState<STTModels | null>(null);
  const [healthLoading, setHealthLoading] = useState(true);
  const [conversations, setConversations] = useState<Conversation[]>([]);

  const [file, setFile] = useState<File | null>(null);
  const [language, setLanguage] = useState("default");
  const [aiReply, setAiReply] = useState(false);
  const [conversationId, setConversationId] = useState(NEW_CONVERSATION);
  const [mode, setMode] = useState<ResponseMode>("phone");

  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<TranscribeResponse | null>(null);
  const [aiReplyResult, setAiReplyResult] = useState<ChatResponse | null>(null);
  const [sendingToAi, setSendingToAi] = useState(false);
  const [aiError, setAiError] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  const refresh = useCallback(async () => {
    setHealthLoading(true);
    const [h, m, c] = await Promise.allSettled([getSTTHealth(), getSTTModels(), listConversations()]);
    setHealth(h.status === "fulfilled" ? h.value : null);
    setModels(m.status === "fulfilled" ? m.value : null);
    setConversations(c.status === "fulfilled" ? c.value.items : []);
    setHealthLoading(false);
  }, []);

  useEffect(() => {
    void refresh();
    return () => abortRef.current?.abort();
  }, [refresh]);

  const extensions = models?.supported_formats.flatMap((f) => f.extensions) ?? [];
  const maxMb = health?.max_file_mb ?? null;

  function pickFile(f: File | null) {
    setError(null);
    if (!f) return setFile(null);
    const ext = f.name.includes(".") ? `.${f.name.split(".").pop()!.toLowerCase()}` : "";
    if (extensions.length && ext && !extensions.includes(ext)) {
      setFile(null);
      return setError(`Files of type '${ext}' are not supported.`);
    }
    if (maxMb && f.size > maxMb * 1024 * 1024) {
      setFile(null);
      return setError(`The file is larger than the ${maxMb} MB limit.`);
    }
    setFile(f);
  }

  async function run() {
    if (!file || busy) return;
    setBusy(true);
    setError(null);
    setResult(null);
    setAiReplyResult(null);
    setAiError(null);
    const controller = new AbortController();
    abortRef.current = controller;
    try {
      const res = await transcribe({
        file,
        language: language === "default" ? "" : language,
        aiReply,
        conversationId: conversationId || null,
        mode,
        signal: controller.signal,
      });
      setResult(res);
      if (res.ai_response) {
        setAiReplyResult(res.ai_response);
        setConversationId(res.ai_response.conversation_id);
        void listConversations().then((c) => setConversations(c.items), () => undefined);
      }
      if (res.ai_error) setAiError(res.ai_error.message);
    } catch (e) {
      if (!(e instanceof DOMException && e.name === "AbortError")) setError(errorText(e));
    } finally {
      setBusy(false);
      abortRef.current = null;
    }
  }

  async function sendToAi() {
    if (!result || sendingToAi) return;
    setSendingToAi(true);
    setAiError(null);
    try {
      const reply = await sendMessage({
        message: result.transcription.text,
        conversationId: conversationId || null,
        mode,
        stream: false,
      });
      setAiReplyResult(reply);
      setConversationId(reply.conversation_id);
      void listConversations().then((c) => setConversations(c.items), () => undefined);
    } catch (e) {
      setAiError(errorText(e));
    } finally {
      setSendingToAi(false);
    }
  }

  function openInPlayground() {
    if (aiReplyResult) localStorage.setItem(PLAYGROUND_CONVERSATION_KEY, aiReplyResult.conversation_id);
  }

  const ready = health?.ready ?? false;
  const t = result?.transcription;
  const healthState = health ? (health.ready ? "ok" : "error") : healthLoading ? "checking" : "unknown";

  return (
    <div className="grid gap-6 xl:grid-cols-[minmax(0,26rem)_minmax(0,1fr)]">
      <Card title="Audio">
        <div className="space-y-5">
          <div className="flex min-w-0 flex-col gap-1" data-testid="stt-model-status">
            <div className="flex flex-wrap items-center gap-2">
              <span className="truncate font-mono text-sm font-medium text-slate-900">
                {health?.model ?? "Speech model"}
              </span>
              <StatusBadge state={healthState} />
              {health?.ready && (
                <span className="text-xs text-slate-500">
                  {health.model_loaded ? `loaded · ${health.device} · ${health.compute_type}` : "will load on first use"}
                </span>
              )}
              <button
                type="button"
                onClick={() => void refresh()}
                className="ml-auto rounded p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-600"
                aria-label="Refresh speech model status"
              >
                <Icon name="refresh" className="h-4 w-4" />
              </button>
            </div>
            {health && !health.ready && health.message && (
              <p className="text-xs text-red-600">{health.message}</p>
            )}
            {!health && !healthLoading && (
              <p className="text-xs text-red-600">Could not read the speech model status from the backend.</p>
            )}
          </div>

          <label
            htmlFor="stt-file"
            onDragOver={(e) => e.preventDefault()}
            onDrop={(e) => {
              e.preventDefault();
              pickFile(e.dataTransfer.files[0] ?? null);
            }}
            className="flex cursor-pointer flex-col items-center gap-2 rounded-lg border border-dashed border-slate-300 px-4 py-6 text-center hover:border-indigo-400 hover:bg-indigo-50/40"
          >
            <Icon name="upload" className="h-6 w-6 text-slate-400" />
            {file ? (
              <span className="break-all text-sm font-medium text-slate-900" data-testid="stt-file-name">
                {file.name} <span className="font-normal text-slate-500">· {(file.size / 1024 / 1024).toFixed(2)} MB</span>
              </span>
            ) : (
              <span className="text-sm text-slate-600">Choose an audio file or drop it here</span>
            )}
            <input
              id="stt-file"
              ref={inputRef}
              type="file"
              aria-label="Audio file"
              accept={extensions.length ? extensions.join(",") : "audio/*"}
              className="sr-only"
              onChange={(e) => pickFile(e.target.files?.[0] ?? null)}
            />
          </label>

          <p className="text-xs leading-5 text-slate-500" data-testid="stt-formats">
            Supported: {models ? models.supported_formats.map((f) => f.label).join(", ") : "WAV, MP3, M4A, FLAC, OGG, WebM"}
            {health && (
              <>
                {" "}· up to {health.max_file_mb} MB and {fmtSeconds(health.max_duration_seconds)}
              </>
            )}
          </p>

          <div className="grid gap-4 sm:grid-cols-2">
            <label className="text-sm">
              <span className="mb-1 block font-medium text-slate-700">Language</span>
              <select
                value={language}
                onChange={(e) => setLanguage(e.target.value)}
                className="w-full rounded-md border border-slate-300 bg-surface px-2 py-1.5 text-sm"
              >
                <option value="default">Default ({health?.language ?? "en"})</option>
                <option value="en">English</option>
                <option value="auto">Detect automatically</option>
              </select>
            </label>
            <label className="text-sm">
              <span className="mb-1 block font-medium text-slate-700">AI conversation</span>
              <select
                value={conversationId}
                onChange={(e) => setConversationId(e.target.value)}
                className="w-full rounded-md border border-slate-300 bg-surface px-2 py-1.5 text-sm"
              >
                <option value={NEW_CONVERSATION}>New conversation</option>
                {conversations.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.message_count} messages · {(c.title ?? "Untitled").slice(0, 40)}
                  </option>
                ))}
              </select>
            </label>
          </div>

          <div className="flex flex-wrap items-center gap-x-5 gap-y-2 text-sm">
            <label className="flex items-center gap-2 text-slate-700">
              <input type="checkbox" checked={aiReply} onChange={(e) => setAiReply(e.target.checked)} />
              Get the AI reply too
            </label>
            {!conversationId && (
              <label className="flex items-center gap-2 text-slate-700">
                Mode
                <select
                  value={mode}
                  onChange={(e) => setMode(e.target.value as ResponseMode)}
                  className="rounded-md border border-slate-300 bg-surface px-2 py-1 text-sm"
                >
                  <option value="phone">Phone</option>
                  <option value="chat">Chat</option>
                </select>
              </label>
            )}
          </div>

          <div className="flex gap-2">
            <button
              type="button"
              onClick={() => void run()}
              disabled={!file || busy || !ready}
              className="inline-flex flex-1 items-center justify-center gap-2 rounded-md bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-500 disabled:cursor-not-allowed disabled:bg-slate-300"
            >
              {busy && <span className="h-4 w-4 animate-spin rounded-full border-2 border-white/40 border-t-white" />}
              {busy ? (aiReply ? "Transcribing and replying…" : "Transcribing…") : "Transcribe"}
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
          {!ready && health && (
            <p className="text-xs text-slate-500">Transcription is disabled until the speech model is available.</p>
          )}
        </div>
      </Card>

      <Card title="Result">
        {error && (
          <div data-testid="stt-error" className="mb-4 rounded-md border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700">
            {error}
          </div>
        )}
        {busy && (
          <div data-testid="stt-loading" className="flex items-center gap-3 py-10 text-sm text-slate-500">
            <span className="h-5 w-5 animate-spin rounded-full border-2 border-slate-300 border-t-indigo-600" />
            Transcribing {file?.name}… long files can take a while on CPU.
          </div>
        )}
        {!busy && !t && !error && (
          <p className="py-10 text-center text-sm text-slate-500">Upload an audio file and press Transcribe.</p>
        )}
        {!busy && t && (
          <div className="space-y-5" data-testid="stt-result">
            <div>
              <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-500">Transcript</h3>
              {t.no_speech ? (
                <p className="text-sm italic text-slate-500" data-testid="stt-transcript">
                  No speech was recognised in this audio.
                </p>
              ) : (
                <p className="whitespace-pre-wrap text-base leading-7 text-slate-900" data-testid="stt-transcript">
                  {t.text}
                </p>
              )}
              {t.has_low_confidence && (
                <p className="mt-2 text-xs text-amber-700">
                  Parts of this audio were unclear; those segments are marked below and may contain mistakes.
                </p>
              )}
            </div>

            <dl className="grid grid-cols-2 gap-x-6 gap-y-3 text-sm sm:grid-cols-3" data-testid="stt-stats">
              {[
                ["Language", t.language ? `${t.language}${t.language_probability != null ? ` (${Math.round(t.language_probability * 100)}%)` : ""}` : "—"],
                ["Audio duration", fmtSeconds(t.audio_duration_s)],
                ["Speech", t.speech_duration_s != null ? fmtSeconds(t.speech_duration_s) : "—"],
                ["Processing time", fmtMs(t.processing_ms)],
                ["Total time", fmtMs(t.total_ms)],
                ["Model", `${t.model} · ${t.device} · ${t.compute_type}`],
              ].map(([k, v]) => (
                <div key={k} className="min-w-0">
                  <dt className="text-xs text-slate-500">{k}</dt>
                  <dd className="truncate font-medium text-slate-900">{v}</dd>
                </div>
              ))}
            </dl>

            {t.segments.length > 0 && (
              <details className="text-sm">
                <summary className="cursor-pointer text-slate-600">Segments ({t.segments.length})</summary>
                <ol className="mt-2 space-y-1">
                  {t.segments.map((s, i) => (
                    <li key={i} className={`flex gap-3 ${s.low_confidence ? "text-amber-700" : "text-slate-700"}`}>
                      <span className="shrink-0 font-mono text-xs text-slate-400">
                        {stamp(s.start)}–{stamp(s.end)}
                      </span>
                      <span>
                        {s.text}
                        {s.low_confidence && <span className="ml-1 text-xs">(unclear)</span>}
                      </span>
                    </li>
                  ))}
                </ol>
              </details>
            )}

            <div className="border-t border-slate-200 pt-4">
              <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-500">AI brain</h3>
              {result?.ai_skipped_reason === "no_speech" && (
                <p className="text-sm text-slate-500">No AI reply: there was no speech to answer.</p>
              )}
              {aiError && (
                <p data-testid="stt-ai-error" className="mb-2 text-sm text-red-700">
                  AI reply failed: {aiError}
                </p>
              )}
              {aiReplyResult ? (
                <div className="space-y-2" data-testid="stt-ai-reply">
                  <p className="rounded-lg bg-slate-100 px-3 py-2 text-sm text-slate-900">{aiReplyResult.reply.content}</p>
                  <p className="text-xs text-slate-500">
                    {aiReplyResult.model} · {fmtMs(aiReplyResult.latency.total_ms)}
                    {aiReplyResult.guardrails.triggered && " · guardrail applied"}
                  </p>
                  <Link
                    href="/playground"
                    onClick={openInPlayground}
                    className="inline-flex text-sm font-medium text-indigo-600 hover:text-indigo-500"
                  >
                    Open this conversation in the AI Playground →
                  </Link>
                </div>
              ) : (
                !t.no_speech && (
                  <button
                    type="button"
                    onClick={() => void sendToAi()}
                    disabled={sendingToAi}
                    className="inline-flex items-center gap-2 rounded-md border border-slate-300 px-3 py-1.5 text-sm text-slate-700 hover:bg-slate-50 disabled:opacity-60"
                  >
                    <Icon name="send" className="h-4 w-4" />
                    {sendingToAi ? "Sending…" : conversationId ? "Send to selected AI conversation" : "Send to AI Playground"}
                  </button>
                )
              )}
            </div>
          </div>
        )}
      </Card>
    </div>
  );
}
