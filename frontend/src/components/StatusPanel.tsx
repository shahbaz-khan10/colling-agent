"use client";

import { Card } from "@/components/Card";
import { Icon } from "@/components/Icon";
import { StatusBadge } from "@/components/StatusBadge";
import { useSystemStatus } from "@/components/StatusProvider";
import type { ComponentStatus } from "@/types/status";

function formatUptime(seconds: number): string {
  const d = Math.floor(seconds / 86_400);
  const h = Math.floor((seconds % 86_400) / 3_600);
  const m = Math.floor((seconds % 3_600) / 60);
  if (d) return `${d}d ${h}h`;
  if (h) return `${h}h ${m}m`;
  return `${m}m ${Math.floor(seconds % 60)}s`;
}

function ServiceRow({
  name,
  detail,
  status,
  loading,
}: {
  name: string;
  detail: string;
  status: ComponentStatus | undefined;
  loading: boolean;
}) {
  return (
    <div className="flex items-start justify-between gap-4 py-3 first:pt-0 last:pb-0">
      <div className="min-w-0">
        <p className="text-sm font-medium text-slate-900">{name}</p>
        <p className="text-xs text-slate-500">{detail}</p>
        {status?.message && <p className="mt-1 text-xs text-red-600">{status.message}</p>}
      </div>
      <div className="flex shrink-0 flex-col items-end gap-1">
        <StatusBadge state={status ? status.status : loading ? "checking" : "unknown"} />
        {status?.latencyMs != null && (
          <span className="text-xs tabular-nums text-slate-500">{status.latencyMs} ms</span>
        )}
      </div>
    </div>
  );
}

export function StatusPanel() {
  const { report, loading, error, refresh } = useSystemStatus();
  const system = report?.system;

  return (
    <div className="grid gap-6 lg:grid-cols-3">
      <Card
        className="lg:col-span-2"
        title={
          <span className="flex items-center justify-between">
            System status
            <button
              type="button"
              onClick={refresh}
              disabled={loading}
              className="inline-flex items-center gap-1 rounded-md px-2 py-1 text-xs font-medium text-slate-600 hover:bg-slate-100 disabled:opacity-50"
            >
              <Icon name="refresh" className="h-3.5 w-3.5" />
              Refresh
            </button>
          </span>
        }
      >
        {error && <p className="mb-3 rounded-md bg-red-50 px-3 py-2 text-sm text-red-700">{error}</p>}
        <div className="divide-y divide-slate-100">
          <ServiceRow
            name="Backend API"
            detail="FastAPI service · /api/v1/health"
            status={report?.backend}
            loading={loading}
          />
          <ServiceRow
            name="Database"
            detail="PostgreSQL · checked by the backend"
            status={report?.database}
            loading={loading}
          />
          <ServiceRow
            name="AI model"
            detail={`Ollama · ${report?.ai.model ?? "configured model"}`}
            status={report?.ai}
            loading={loading}
          />
          <ServiceRow
            name="Speech-to-text"
            detail={`faster-whisper · ${report?.stt.model ?? "configured model"}${report?.stt.device ? ` · ${report.stt.device}` : ""}`}
            status={report?.stt}
            loading={loading}
          />
          <ServiceRow
            name="Text-to-speech"
            detail={`Qwen3-TTS · ${report?.tts.model ?? "configured model"}${report?.tts.device ? ` · ${report.tts.device}` : ""}`}
            status={report?.tts}
            loading={loading}
          />
          <ServiceRow
            name="Voice conversation"
            detail={`Turn-taking engine · ${report?.realtime.vad ?? "Silero VAD"}`}
            status={report?.realtime}
            loading={loading}
          />
          <ServiceRow
            name="Product knowledge"
            detail={`Embeddings · ${report?.knowledge.model ?? "configured model"}${
              report?.knowledge.products != null ? ` · ${report.knowledge.products} active products` : ""
            }`}
            status={report?.knowledge}
            loading={loading}
          />
        </div>
        {report && (
          <p className="mt-4 text-xs text-slate-400">
            Last checked {new Date(report.checkedAt).toLocaleTimeString()}
          </p>
        )}
      </Card>

      <Card title="Service information">
        {system ? (
          <dl className="space-y-3 text-sm">
            {[
              ["Version", system.version],
              ["Environment", system.environment],
              ["API version", system.api_version],
              ["Build phase", `Phase ${system.phase}`],
              ["Uptime", formatUptime(system.uptime_seconds)],
            ].map(([label, value]) => (
              <div key={label} className="flex justify-between gap-4">
                <dt className="text-slate-500">{label}</dt>
                <dd className="font-medium text-slate-900">{value}</dd>
              </div>
            ))}
          </dl>
        ) : (
          <p className="text-sm text-slate-500">
            {loading ? "Loading…" : "Not available while the backend is unreachable."}
          </p>
        )}
      </Card>
    </div>
  );
}
