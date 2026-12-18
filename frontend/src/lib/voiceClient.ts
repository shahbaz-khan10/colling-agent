import type { RealtimeHealth, ServerEvent } from "@/types/realtime";

export async function getRealtimeHealth(): Promise<RealtimeHealth> {
  const res = await fetch("/api/realtime/health", { cache: "no-store" });
  const body = await res.json();
  if (!res.ok && !body?.status) throw new Error(body?.error?.message || "The voice engine is unreachable.");
  return body as RealtimeHealth;
}

async function connection(): Promise<{ websocket_url: string; ticket: string }> {
  const res = await fetch("/api/realtime/config", { cache: "no-store" });
  if (!res.ok) throw new Error(res.status === 401 ? "Please sign in again." : "Could not get the voice connection address.");
  return (await res.json()) as { websocket_url: string; ticket: string };
}

export type ConnectionStatus = "idle" | "connecting" | "live" | "ended" | "error";

export interface VoiceCallbacks {
  onEvent: (event: ServerEvent) => void;
  onStatus: (status: ConnectionStatus, detail?: string) => void;
  onLevel: (rms: number) => void;
  /** Our own measurement: customer stopped (server says speech_ended) → first AI audio audible. */
  onHeardDelay?: (turn: number, ms: number) => void;
}

export interface StartOptions {
  voice?: string;
  conversationId?: string;
}

/**
 * Browser side of a voice conversation: microphone → 16 kHz PCM → WebSocket,
 * and WAV sentences from the server → speakers, one after another. Playback
 * stops immediately when the server detects that the customer interrupts.
 */
export class VoiceClient {
  private ws: WebSocket | null = null;
  private ctx: AudioContext | null = null;
  private stream: MediaStream | null = null;
  private node: AudioWorkletNode | null = null;
  private queue: { seq: number; turn: number; buffer: AudioBuffer }[] = [];
  private current: { seq: number; source: AudioBufferSourceNode } | null = null;
  private dropTurn: number | null = null;
  private speechEndedAt: number | null = null;
  private measuredTurns = new Set<number>();
  private stopping = false;

  constructor(private readonly cb: VoiceCallbacks) {}

  async start(options: StartOptions = {}): Promise<void> {
    this.cb.onStatus("connecting");
    this.stopping = false;
    try {
      this.stream = await navigator.mediaDevices.getUserMedia({
        audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      });
    } catch (err) {
      this.cb.onStatus("error", err instanceof DOMException && err.name === "NotAllowedError"
        ? "Microphone permission was denied."
        : "No microphone is available.");
      return;
    }
    this.ctx = new AudioContext();
    await this.ctx.audioWorklet.addModule("/worklets/pcm-capture.js");
    const source = this.ctx.createMediaStreamSource(this.stream);
    this.node = new AudioWorkletNode(this.ctx, "pcm-capture");
    const mute = this.ctx.createGain();
    mute.gain.value = 0;
    source.connect(this.node).connect(mute).connect(this.ctx.destination);

    let url: string;
    let ticket: string;
    try {
      ({ websocket_url: url, ticket } = await connection());
    } catch (err) {
      this.cleanup();
      this.cb.onStatus("error", (err as Error).message);
      return;
    }
    const ws = new WebSocket(url);
    ws.binaryType = "arraybuffer";
    this.ws = ws;
    ws.onopen = () => {
      ws.send(JSON.stringify({ type: "start", ticket, voice: options.voice || undefined, conversation_id: options.conversationId || undefined }));
    };
    ws.onmessage = (e) => {
      if (typeof e.data !== "string") return;
      let event: ServerEvent;
      try {
        event = JSON.parse(e.data) as ServerEvent;
      } catch {
        return;
      }
      this.handle(event);
    };
    ws.onerror = () => {
      if (!this.stopping) this.cb.onStatus("error", "The connection to the voice engine failed.");
    };
    ws.onclose = (e) => {
      const unexpected = !this.stopping;
      this.cleanup();
      if (unexpected) this.cb.onStatus(e.code === 1000 ? "ended" : "error", e.code === 1000 ? undefined : "The connection was closed.");
    };
    this.node.port.onmessage = (e: MessageEvent<{ pcm: ArrayBuffer; level: number }>) => {
      this.cb.onLevel(e.data.level);
      if (this.ws?.readyState === WebSocket.OPEN) this.ws.send(e.data.pcm);
    };
  }

  stop(): void {
    this.stopping = true;
    if (this.ws?.readyState === WebSocket.OPEN) this.ws.send(JSON.stringify({ type: "stop" }));
    else this.cleanup();
  }

  private handle(event: ServerEvent): void {
    switch (event.type) {
      case "ready":
        this.cb.onStatus("live");
        break;
      case "speech_ended":
        this.speechEndedAt = performance.now();
        break;
      case "audio":
        void this.enqueue(event);
        break;
      case "stop_playback":
        this.stopPlayback(event.turn);
        break;
      case "ended":
        this.stopping = true;
        this.cb.onEvent(event);
        this.cb.onStatus("ended", event.reason);
        this.ws?.close(1000);
        return;
    }
    this.cb.onEvent(event);
  }

  private async enqueue(event: Extract<ServerEvent, { type: "audio" }>): Promise<void> {
    if (!this.ctx || event.turn === this.dropTurn) return;
    try {
      const bytes = Uint8Array.from(atob(event.data), (c) => c.charCodeAt(0));
      const buffer = await this.ctx.decodeAudioData(bytes.buffer);
      if (event.turn === this.dropTurn) return;
      this.queue.push({ seq: event.seq, turn: event.turn, buffer });
      if (!this.current) this.playNext();
    } catch (err) {
      this.send({ type: "playback", event: "error", seq: event.seq, error: (err as Error).name || "decode_failed" });
    }
  }

  private playNext(): void {
    const item = this.queue.shift();
    if (!item || !this.ctx) {
      this.current = null;
      return;
    }
    const source = this.ctx.createBufferSource();
    source.buffer = item.buffer;
    source.connect(this.ctx.destination);
    source.onended = () => {
      if (this.current?.source !== source) return; // stopped by an interruption
      this.send({ type: "playback", event: "ended", seq: item.seq });
      this.current = null;
      this.playNext();
    };
    this.current = { seq: item.seq, source };
    source.start();
    this.send({ type: "playback", event: "started", seq: item.seq });
    // Only answers to something the customer said (not a check-in after silence).
    if (this.speechEndedAt !== null && !this.measuredTurns.has(item.turn)) {
      this.measuredTurns.add(item.turn);
      this.cb.onHeardDelay?.(item.turn, performance.now() - this.speechEndedAt);
      this.speechEndedAt = null;
    }
  }

  private stopPlayback(turn: number | null): void {
    this.dropTurn = turn;
    this.queue = [];
    const playing = this.current;
    this.current = null;
    try {
      playing?.source.stop();
    } catch {
      /* already stopped */
    }
  }

  private send(message: Record<string, unknown>): void {
    if (this.ws?.readyState === WebSocket.OPEN) this.ws.send(JSON.stringify(message));
  }

  private cleanup(): void {
    this.stopPlayback(null);
    this.node?.port.close();
    this.node?.disconnect();
    this.stream?.getTracks().forEach((t) => t.stop());
    void this.ctx?.close().catch(() => undefined);
    this.node = null;
    this.stream = null;
    this.ctx = null;
    this.ws = null;
  }
}
