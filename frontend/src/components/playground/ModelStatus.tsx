import { StatusBadge } from "@/components/StatusBadge";
import type { AIHealth } from "@/types/ai";

/** Model name + connection state, from GET /api/v1/ai/health. */
export function ModelStatus({ health, loading }: { health: AIHealth | null; loading: boolean }) {
  const state = health ? (health.status === "ok" ? "ok" : "error") : loading ? "checking" : "unknown";
  return (
    <div className="flex min-w-0 flex-col gap-1">
      <div className="flex flex-wrap items-center gap-2">
        <span className="truncate font-mono text-sm font-medium text-slate-900">
          {health?.model ?? "Model"}
        </span>
        <StatusBadge state={state} />
        {health?.status === "ok" && (
          <span className="text-xs text-slate-500">
            {health.model_loaded ? "loaded in memory" : "will load on first message"}
          </span>
        )}
      </div>
      {health && health.status !== "ok" && health.message && (
        <p className="text-xs text-red-600">{health.message}</p>
      )}
    </div>
  );
}
