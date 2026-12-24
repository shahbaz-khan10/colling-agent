"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";

import { Card } from "@/components/Card";
import { Icon } from "@/components/Icon";
import { PLAYGROUND_CONVERSATION_KEY } from "@/lib/aiClient";
import { getVoices } from "@/lib/ttsClient";
import { type ConnectionStatus, VoiceClient, getRealtimeHealth } from "@/lib/voiceClient";
import type { EngineState, RealtimeHealth, ServerEvent } from "@/types/realtime";
import type { VoicesResponse } from "@/types/tts";

type Entry = {
  id: string;
  role: "customer" | "agent" | "system";
  turn?: number;
  text: string;
  pending?: boolean; // customer: waiting to hear the rest
  withdrawn?: boolean; // agent: reply dropped because the customer kept talking
  interrupted?: boolean;
  notice?: boolean; // agent: re-prompt or apology, not an answer
  textOnly?: boolean;
  error?: boolean;
};

type Metrics = Extract<ServerEvent, { type: "turn_metrics" }> & { heard_ms?: number };

const STATE_LABEL: Record<EngineState, string> = {
  idle: "Not connected",
  listening: "Listening",
  customer_speaking: "You are speaking",
  processing: "Thinking",
  ai_speaking: "Agent speaking",
  interrupted: "Interrupted",
};

const STATE_STYLE: Record<EngineState, string> = {
  idle: "bg-slate-100 text-slate-600 ring-slate-200",
  listening: "bg-emerald-50 text-emerald-700 ring-emerald-200",
  customer_speaking: "bg-sky-50 text-sky-700 ring-sky-200",
  processing: "bg-amber-50 text-amber-700 ring-amber-200",
  ai_speaking: "bg-indigo-50 text-indigo-700 ring-indigo-200",
  interrupted: "bg-rose-50 text-rose-700 ring-rose-200",
};

const fmtMs = (ms: number | null | undefined) =>
  ms == null ? "—" : ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toFixed(1)} s`;

let nextId = 0;
const uid = () => `e${++nextId}`;

function summarize(e: ServerEvent): string {
  switch (e.type) {
    case "state":
      return `${e.previous ?? "?"} → ${e.state}`;
    case "speech_ended":
      return `${e.speech_ms} ms of speech`;
    case "transcript":
      return `turn ${e.turn}, ${e.final ? "final" : "unfinished"}, STT ${fmtMs(e.stt_ms)}`;
    case "ai_reply":
      return `turn ${e.turn}, AI ${fmtMs(e.llm_ms)}`;
    case "audio":
      return `turn ${e.turn} #${e.seq}: ${e.duration_s.toFixed(1)} s audio, TTS ${fmtMs(e.tts_ms)}`;
    case "turn_metrics":
      return `turn ${e.turn}: first audio ${fmtMs(e.response_ms)} after end of speech`;
    case "error":
      return `${e.code}: ${e.message}`;
    case "ended":
    case "ignored":
    case "turn_withdrawn":
    case "stop_playback":
      return "reason" in e ? String(e.reason) : "";
    case "waiting_for_more":
      return `waiting up to ${e.wait_ms} ms`;
    default:
      return "";
  }
}

export function LiveConversation() {
  const [health, setHealth] = useState<RealtimeHealth | null>(null);
  const [healthError, setHealthError] = useState<string | null>(null);
  const [voices, setVoices] = useState<VoicesResponse | null>(null);
  const [voiceId, setVoiceId] = useState("");

  const [status, setStatus] = useState<ConnectionStatus>("idle");
  const [statusDetail, setStatusDetail] = useState<string | null>(null);
  const [engineState, setEngineState] = useState<EngineState>("idle");
  const [level, setLevel] = useState(0);
  const [entries, setEntries] = useState<Entry[]>([]);
  const [metrics, setMetrics] = useState<Metrics[]>([]);
  const [log, setLog] = useState<{ t: number; type: string; text: string }[]>([]);
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [ttsAvailable, setTtsAvailable] = useState(true);

  const clientRef = useRef<VoiceClient | null>(null);
  const startedAt = useRef(0);
  const bottomRef = useRef<HTMLDivElement | null>(null);

  const refresh = useCallback(async () => {
    try {
      setHealth(await getRealtimeHealth());
      setHealthError(null);
    } catch (err) {
      setHealth(null);
      setHealthError((err as Error).message);
    }
    try {
      const v = await getVoices();
      setVoices(v);
      setVoiceId((cur) => cur || v.default_voice || v.voices[0]?.id || "");
    } catch {
      setVoices(null);
    }
  }, []);

  useEffect(() => {
    void refresh();
    return () => clientRef.current?.stop();
  }, [refresh]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView?.({ block: "nearest" });
  }, [entries]);

  const onEvent = useCallback((e: ServerEvent) => {
    if (e.type !== "pong") {
      setLog((l) => [...l.slice(-199), { t: performance.now() - startedAt.current, type: e.type, text: summarize(e) }]);
    }
    switch (e.type) {
      case "ready":
        setTtsAvailable(e.tts_available);
        if (e.conversation_id) setConversationId(e.conversation_id);
        break;
      case "state":
        setEngineState(e.state);
        break;
      case "conversation":
        setConversationId(e.conversation_id);
        break;
      case "transcript":
        setEntries((list) => [
          ...list.filter((x) => !(x.role === "customer" && x.pending)),
          { id: uid(), role: "customer", turn: e.turn, text: e.text, pending: !e.final },
        ]);
        break;
      case "ai_reply":
        setConversationId(e.conversation_id);
        setEntries((list) => [...list, { id: uid(), role: "agent", turn: e.turn, text: e.text }]);
        break;
      case "audio":
        // Spoken lines that are not answers (re-prompt, apology) have no ai_reply.
        setEntries((list) => {
          if (list.some((x) => x.role === "agent" && x.turn === e.turn)) return list;
          return [...list, { id: uid(), role: "agent", turn: e.turn, text: e.text, notice: true }];
        });
        setEntries((list) =>
          list.map((x) =>
            x.role === "agent" && x.notice && x.turn === e.turn && !x.text.includes(e.text) ? { ...x, text: `${x.text} ${e.text}` } : x,
          ),
        );
        break;
      case "turn_withdrawn":
        setEntries((list) =>
          list.map((x) => (x.turn === e.turn ? { ...x, withdrawn: x.role === "agent", pending: false } : x)).filter(
            (x) => !(x.role === "customer" && x.turn === e.turn),
          ),
        );
        break;
      case "stop_playback":
        setEntries((list) => list.map((x) => (x.role === "agent" && x.turn === e.turn ? { ...x, interrupted: true } : x)));
        break;
      case "text_only":
        setEntries((list) =>
          list.some((x) => x.role === "agent" && x.turn === e.turn && x.text.includes(e.text))
            ? list.map((x) => (x.role === "agent" && x.turn === e.turn ? { ...x, textOnly: true } : x))
            : [...list, { id: uid(), role: "agent", turn: e.turn, text: e.text, textOnly: true, notice: true }],
        );
        break;
      case "ignored":
        setEntries((list) => [...list, { id: uid(), role: "system", text: "Heard a sound but no words — ignored." }]);
        break;
      case "error":
        setEntries((list) => [...list, { id: uid(), role: "system", text: e.message, error: true }]);
        break;
      case "turn_metrics":
        setMetrics((m) => [...m.filter((x) => x.turn !== e.turn), { ...m.find((x) => x.turn === e.turn), ...e }]);
        break;
      case "ended":
        setEngineState("idle");
        setEntries((list) => [
          ...list,
          {
            id: uid(),
            role: "system",
            text: e.reason === "customer_silent" ? "Ended: no answer after the check-in." : "Conversation ended.",
          },
        ]);
        break;
    }
  }, []);

  const start = useCallback(async () => {
    setEntries([]);
    setMetrics([]);
    setLog([]);
    setStatusDetail(null);
    startedAt.current = performance.now();
    const client = new VoiceClient({
      onEvent,
      onStatus: (s, detail) => {
        setStatus(s);
        setStatusDetail(detail ?? null);
        if (s !== "live") setLevel(0);
        if (s === "ended" || s === "error") setEngineState("idle");
      },
      onLevel: setLevel,
      onHeardDelay: (turn, ms) =>
        setMetrics((m) => {
          const found = m.find((x) => x.turn === turn);
          return found ? m.map((x) => (x.turn === turn ? { ...x, heard_ms: ms } : x)) : [...m, { turn, heard_ms: ms } as Metrics];
        }),
    });
    clientRef.current = client;
    await client.start({ voice: voiceId, conversationId: conversationId ?? undefined });
  }, [onEvent, voiceId, conversationId]);

  const stop = useCallback(() => {
    clientRef.current?.stop();
  }, []);

  const live = status === "live" || status === "connecting";
  const unavailable = health?.status === "unavailable" || (!health && !!healthError);
  const meter = Math.min(100, Math.round(Math.sqrt(level) * 220));

  return (
    <div className="grid gap-6 lg:grid-cols-3">
      <div className="space-y-6 lg:col-span-2">
        <Card>
          <div className="flex flex-col items-center gap-4 py-2 text-center sm:flex-row sm:text-left">
            <span
              data-testid="engine-state"
              data-state={engineState}
              className={`inline-flex min-w-40 items-center justify-center gap-2 rounded-full px-4 py-2 text-sm font-semibold ring-1 ring-inset ${STATE_STYLE[engineState]}`}
            >
              <span
                className={`h-2 w-2 rounded-full bg-current ${engineState === "customer_speaking" || engineState === "ai_speaking" ? "animate-pulse" : ""}`}
                aria-hidden="true"
              />
              {STATE_LABEL[engineState]}
            </span>
            <div className="flex-1">
              <div className="h-2 w-full overflow-hidden rounded-full bg-slate-100" aria-label="Microphone level" role="meter" aria-valuenow={meter} aria-valuemin={0} aria-valuemax={100}>
                <div className="h-full rounded-full bg-sky-500 transition-[width] duration-75" style={{ width: `${live ? meter : 0}%` }} />
              </div>
              <p className="mt-1 text-xs text-slate-500">
                {status === "connecting"
                  ? "Connecting… allow microphone access if the browser asks."
                  : status === "live"
                    ? "Speak naturally. The agent answers after you pause; you can talk over it to interrupt."
                    : "Use headphones so the agent does not hear itself."}
              </p>
            </div>
            {live ? (
              <button
                type="button"
                onClick={stop}
                className="inline-flex items-center gap-2 rounded-md bg-rose-600 px-4 py-2 text-sm font-semibold text-white hover:bg-rose-700"
              >
                <Icon name="close" className="h-4 w-4" /> End conversation
              </button>
            ) : (
              <button
                type="button"
                onClick={() => void start()}
                disabled={unavailable}
                className="inline-flex items-center gap-2 rounded-md bg-indigo-600 px-4 py-2 text-sm font-semibold text-white hover:bg-indigo-700 disabled:cursor-not-allowed disabled:bg-slate-300"
              >
                <Icon name="mic" className="h-4 w-4" /> {entries.length ? "Start again" : "Start conversation"}
              </button>
            )}
          </div>
          {statusDetail && status === "error" && (
            <p role="alert" data-testid="connection-error" className="mt-3 rounded-md bg-rose-50 px-3 py-2 text-sm text-rose-700">
              {statusDetail}
            </p>
          )}
          {!ttsAvailable && status === "live" && (
            <p className="mt-3 rounded-md bg-amber-50 px-3 py-2 text-sm text-amber-800">
              Speech output is not available in this backend; replies are shown as text.
            </p>
          )}
        </Card>

        <Card title="Conversation">
          <div data-testid="transcript" className="max-h-[28rem] min-h-40 space-y-3 overflow-y-auto">
            {entries.length === 0 && (
              <p className="py-8 text-center text-sm text-slate-500">
                Start the conversation and say something, for example “Hi, do you sell wireless headphones?”
              </p>
            )}
            {entries.map((x) =>
              x.role === "system" ? (
                <p key={x.id} className={`text-center text-xs ${x.error ? "text-rose-600" : "text-slate-500"}`}>
                  {x.text}
                </p>
              ) : (
                <div key={x.id} className={`flex ${x.role === "customer" ? "justify-end" : "justify-start"}`}>
                  <div
                    data-testid={x.role === "customer" ? "customer-line" : "agent-line"}
                    className={`max-w-[85%] rounded-lg px-3 py-2 text-sm ${
                      x.role === "customer" ? "bg-sky-600 text-white" : x.notice ? "bg-amber-50 text-amber-900" : "bg-slate-100 text-slate-900"
                    } ${x.withdrawn ? "opacity-50 line-through" : ""}`}
                  >
                    <p>{x.text}</p>
                    <p className={`mt-1 text-[11px] ${x.role === "customer" ? "text-sky-100" : "text-slate-500"}`}>
                      {x.role === "customer" ? "You" : "Agent"}
                      {x.pending && " · waiting for you to finish…"}
                      {x.withdrawn && " · not said (you kept talking)"}
                      {x.interrupted && " · interrupted"}
                      {x.notice && !x.textOnly && " · check-in"}
                      {x.textOnly && " · text only"}
                    </p>
                  </div>
                </div>
              ),
            )}
            <div ref={bottomRef} />
          </div>
          {conversationId && (
            <p className="mt-4 text-xs text-slate-500">
              Saved as a conversation with memory.{" "}
              <Link
                className="text-indigo-600 hover:underline"
                href="/playground"
                onClick={() => localStorage.setItem(PLAYGROUND_CONVERSATION_KEY, conversationId)}
              >
                Open in AI Playground
              </Link>
            </p>
          )}
        </Card>

        <Card title="Response times">
          {metrics.length === 0 ? (
            <p className="text-sm text-slate-500">Measured for every answer once the conversation starts.</p>
          ) : (
            <div className="overflow-x-auto">
              <table data-testid="metrics" className="w-full text-left text-sm">
                <thead className="text-xs text-slate-500">
                  <tr>
                    <th className="py-1 pr-3 font-medium">Turn</th>
                    <th className="py-1 pr-3 font-medium">Speech → text</th>
                    <th className="py-1 pr-3 font-medium">AI reply</th>
                    <th className="py-1 pr-3 font-medium">First speech</th>
                    <th className="py-1 pr-3 font-medium">Pause → first audio</th>
                    <th className="py-1 font-medium">Heard in browser</th>
                  </tr>
                </thead>
                <tbody>
                  {metrics.filter((m) => m.kind === undefined || m.kind === "reply").map((m) => (
                    <tr key={m.turn} className="border-t border-slate-100">
                      <td className="py-1 pr-3">{m.turn}</td>
                      <td className="py-1 pr-3">{fmtMs(m.stt_ms)}</td>
                      <td className="py-1 pr-3">{fmtMs(m.llm_ms)}</td>
                      <td className="py-1 pr-3">{fmtMs(m.tts_first_ms)}</td>
                      <td className="py-1 pr-3">{fmtMs(m.response_ms)}</td>
                      <td className="py-1">{fmtMs(m.heard_ms)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <p className="mt-2 text-xs text-slate-500">
                “Pause → first audio” starts when the engine decides you finished ({health?.settings.end_silence_ms ?? "…"} ms after your last word).
              </p>
            </div>
          )}
        </Card>
      </div>

      <div className="space-y-6">
        <Card
          title={
            <span className="flex items-center">
              Voice engine
              <button
                type="button"
                onClick={() => void refresh()}
                aria-label="Refresh engine status"
                className="ml-auto rounded p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-600"
              >
                <Icon name="refresh" className="h-4 w-4" />
              </button>
            </span>
          }
        >
          {healthError && (
            <p data-testid="engine-unreachable" className="text-sm text-rose-600">
              {healthError}
            </p>
          )}
          {health && (
            <div data-testid="engine-health" className="space-y-2 text-sm">
              {(["vad", "stt", "ai", "tts"] as const).map((k) => (
                <div key={k} className="flex items-start justify-between gap-3">
                  <span className="text-slate-600">
                    {{ vad: "Speech detection", stt: "Speech to text", ai: "AI brain", tts: "Text to speech" }[k]}
                  </span>
                  <span className={`text-right text-xs font-medium ${health[k].ready ? "text-emerald-700" : "text-rose-600"}`}>
                    {health[k].ready ? "Ready" : "Not ready"}
                    <span className="block font-normal text-slate-500">{health[k].detail}</span>
                  </span>
                </div>
              ))}
              {health.message && <p className="rounded-md bg-amber-50 px-3 py-2 text-xs text-amber-800">{health.message}</p>}
            </div>
          )}
          <label className="mt-4 block text-sm font-medium text-slate-700" htmlFor="voice">
            Agent voice
          </label>
          <select
            id="voice"
            value={voiceId}
            disabled={live || !voices}
            onChange={(e) => setVoiceId(e.target.value)}
            className="mt-1 w-full rounded-md border border-slate-300 bg-surface px-2 py-1.5 text-sm"
          >
            {voices?.voices.map((v) => (
              <option key={v.id} value={v.id}>
                {v.label}
              </option>
            ))}
            {!voices && <option value="">Default</option>}
          </select>
          {conversationId && !live && (
            <button
              type="button"
              onClick={() => setConversationId(null)}
              className="mt-3 text-xs text-indigo-600 hover:underline"
            >
              Next time, start a new conversation (forget this one)
            </button>
          )}
          {health && (
            <dl className="mt-4 grid grid-cols-2 gap-x-3 gap-y-1 text-xs text-slate-500">
              <dt>End of turn after</dt>
              <dd className="text-right text-slate-700">{health.settings.end_silence_ms} ms silence</dd>
              <dt>Unfinished sentence wait</dt>
              <dd className="text-right text-slate-700">+{health.settings.incomplete_wait_ms} ms</dd>
              <dt>Interrupt after</dt>
              <dd className="text-right text-slate-700">{health.settings.barge_in_min_ms} ms speech</dd>
              <dt>Check-in after</dt>
              <dd className="text-right text-slate-700">{health.settings.silence_timeout_s} s silence</dd>
            </dl>
          )}
        </Card>

        <Card title="Event log">
          <ol data-testid="event-log" className="max-h-80 space-y-1 overflow-y-auto font-mono text-[11px] text-slate-600">
            {log.length === 0 && <li className="font-sans text-sm text-slate-500">Events appear here during a conversation.</li>}
            {log.map((l, i) => (
              <li key={i}>
                <span className="text-slate-400">{(l.t / 1000).toFixed(2)}s</span> <span className="text-slate-900">{l.type}</span>{" "}
                {l.text}
              </li>
            ))}
          </ol>
        </Card>
      </div>
    </div>
  );
}
