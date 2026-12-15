import { NextResponse } from "next/server";

import { backendInternalUrl } from "@/lib/config";
import type { ComponentStatus, StatusReport, SystemInfo } from "@/types/status";

export const dynamic = "force-dynamic";

// Must exceed the backend's DB connect timeout (DB_CONNECT_TIMEOUT_SECONDS, default 3s),
// otherwise "database down" is misreported as "backend down".
const TIMEOUT_MS = 8_000;

interface BackendHealth {
  status: "ok" | "degraded";
  database: { status: "ok" | "error"; latency_ms: number | null; message: string | null };
}

async function fetchJson(path: string): Promise<{ res: Response; body: unknown; ms: number }> {
  const started = performance.now();
  const res = await fetch(`${backendInternalUrl()}${path}`, {
    cache: "no-store",
    signal: AbortSignal.timeout(TIMEOUT_MS),
    headers: { Accept: "application/json" },
  });
  const body: unknown = await res.json().catch(() => null);
  return { res, body, ms: Math.round(performance.now() - started) };
}

function isBackendHealth(value: unknown): value is BackendHealth {
  return (
    typeof value === "object" &&
    value !== null &&
    "database" in value &&
    typeof (value as BackendHealth).database?.status === "string"
  );
}

/**
 * Reports backend and database reachability as seen from the Next.js server.
 * Always answers 200: this route describes other services' health, and the
 * frontend itself is up if it can answer at all.
 */
export async function GET() {
  const unknownDb: ComponentStatus = {
    status: "unknown",
    latencyMs: null,
    message: "Unavailable while the backend is unreachable",
  };

  let backend: ComponentStatus;
  let database: ComponentStatus = unknownDb;
  let system: SystemInfo | null = null;

  try {
    const health = await fetchJson("/api/v1/health");
    if (isBackendHealth(health.body)) {
      backend = { status: "ok", latencyMs: health.ms, message: null };
      database = {
        status: health.body.database.status,
        latencyMs: health.body.database.latency_ms,
        message: health.body.database.message,
      };
    } else {
      backend = {
        status: "error",
        latencyMs: health.ms,
        message: `Unexpected response (HTTP ${health.res.status})`,
      };
    }
  } catch (error) {
    const timedOut = error instanceof Error && error.name === "TimeoutError";
    backend = {
      status: "error",
      latencyMs: null,
      message: timedOut ? "Backend did not respond in time" : "Backend is unreachable",
    };
  }

  if (backend.status === "ok") {
    try {
      const info = await fetchJson("/api/v1/system/info");
      if (info.res.ok) system = info.body as SystemInfo;
    } catch {
      // System info is optional for the dashboard; health already reported.
    }
  }

  let ai: StatusReport["ai"] = { ...unknownDb, model: null };
  if (backend.status === "ok") {
    try {
      const res = await fetchJson("/api/v1/ai/health");
      const body = res.body as { status?: string; model?: string; message?: string | null; latency_ms?: number | null };
      if (body && typeof body.status === "string") {
        ai = {
          status: body.status === "ok" ? "ok" : "error",
          latencyMs: body.latency_ms ?? null,
          message: body.message ?? null,
          model: body.model ?? null,
        };
      }
    } catch {
      ai = { status: "error", latencyMs: null, message: "AI health check did not respond", model: null };
    }
  }

  let stt: StatusReport["stt"] = { ...unknownDb, model: null, device: null };
  if (backend.status === "ok") {
    try {
      const res = await fetchJson("/api/v1/stt/health");
      const body = res.body as { ready?: boolean; model?: string; device?: string | null; message?: string | null };
      if (body && typeof body.ready === "boolean") {
        stt = {
          status: body.ready ? "ok" : "error",
          latencyMs: res.ms,
          message: body.message ?? null,
          model: body.model ?? null,
          device: body.device ?? null,
        };
      }
    } catch {
      stt = { status: "error", latencyMs: null, message: "Speech health check did not respond", model: null, device: null };
    }
  }

  let tts: StatusReport["tts"] = { ...unknownDb, model: null, device: null };
  if (backend.status === "ok") {
    try {
      const res = await fetchJson("/api/v1/tts/health");
      const body = res.body as { ready?: boolean; model?: string; device?: string | null; message?: string | null };
      if (body && typeof body.ready === "boolean") {
        tts = {
          status: body.ready ? "ok" : "error",
          latencyMs: res.ms,
          message: body.message ?? null,
          model: body.model ?? null,
          device: body.device ?? null,
        };
      }
    } catch {
      tts = { status: "error", latencyMs: null, message: "Speech generator health check did not respond", model: null, device: null };
    }
  }

  let realtime: StatusReport["realtime"] = { ...unknownDb, vad: null };
  if (backend.status === "ok") {
    try {
      const res = await fetchJson("/api/v1/realtime/health");
      const body = res.body as { status?: string; message?: string | null; vad?: { detail?: string | null } };
      if (body && typeof body.status === "string") {
        realtime = {
          // "degraded" = works, but answers as text because TTS is missing.
          status: body.status === "unavailable" ? "error" : "ok",
          latencyMs: res.ms,
          message: body.message ?? null,
          vad: body.vad?.detail ?? null,
        };
      }
    } catch {
      realtime = { status: "error", latencyMs: null, message: "Voice engine health check did not respond", vad: null };
    }
  }

  let knowledge: StatusReport["knowledge"] = { ...unknownDb, model: null, products: null };
  if (backend.status === "ok") {
    try {
      const res = await fetchJson("/api/v1/knowledge/health");
      const body = res.body as {
        status?: string;
        embedding_model?: string;
        embedding_error?: string | null;
        active_products?: number;
        pending_chunks?: number;
      };
      if (body && typeof body.status === "string") {
        const pending = body.pending_chunks ?? 0;
        knowledge = {
          status: body.status === "ok" ? "ok" : "error",
          latencyMs: res.ms,
          message:
            body.embedding_error ??
            (pending > 0 ? `${pending} chunk(s) wait for embeddings: run reindex` : body.status === "disabled" ? "Disabled" : null),
          model: body.embedding_model ?? null,
          products: body.active_products ?? null,
        };
      }
    } catch {
      knowledge = { status: "error", latencyMs: null, message: "Knowledge health check did not respond", model: null, products: null };
    }
  }

  const report: StatusReport = {
    backend,
    database,
    ai,
    stt,
    tts,
    realtime,
    knowledge,
    system,
    checkedAt: new Date().toISOString(),
  };
  return NextResponse.json(report, { headers: { "Cache-Control": "no-store" } });
}
