import type { ComponentState } from "@/types/status";

const STYLES: Record<ComponentState | "checking", { dot: string; text: string; label: string }> = {
  ok: { dot: "bg-emerald-500", text: "text-emerald-700 bg-emerald-50 ring-emerald-200", label: "Connected" },
  error: { dot: "bg-red-500", text: "text-red-700 bg-red-50 ring-red-200", label: "Unavailable" },
  unknown: { dot: "bg-slate-400", text: "text-slate-600 bg-slate-100 ring-slate-200", label: "Unknown" },
  checking: { dot: "bg-slate-300", text: "text-slate-500 bg-slate-50 ring-slate-200", label: "Checking…" },
};

export function StatusBadge({ state }: { state: ComponentState | "checking" }) {
  const style = STYLES[state];
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-xs font-medium ring-1 ring-inset ${style.text}`}
    >
      <span className={`h-1.5 w-1.5 rounded-full ${style.dot}`} aria-hidden="true" />
      {style.label}
    </span>
  );
}
