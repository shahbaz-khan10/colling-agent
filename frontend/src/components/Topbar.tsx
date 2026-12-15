"use client";

import { Icon } from "@/components/Icon";
import { StatusBadge } from "@/components/StatusBadge";
import { useSystemStatus } from "@/components/StatusProvider";

export function Topbar({ onMenuClick }: { onMenuClick: () => void }) {
  const { report, loading } = useSystemStatus();
  const apiState = report ? report.backend.status : loading ? "checking" : "unknown";
  const environment = report?.system?.environment;

  return (
    <header className="sticky top-0 z-20 flex h-16 shrink-0 items-center gap-4 border-b border-slate-200 bg-white px-4 sm:px-6">
      <button
        type="button"
        onClick={onMenuClick}
        className="-ml-1 rounded-md p-2 text-slate-600 hover:bg-slate-100 lg:hidden"
        aria-label="Open navigation"
      >
        <Icon name="menu" />
      </button>

      <div className="flex flex-1 items-center justify-end gap-3">
        {environment && (
          <span className="hidden rounded-md bg-slate-100 px-2 py-1 text-xs font-medium uppercase tracking-wide text-slate-600 sm:inline">
            {environment}
          </span>
        )}
        <div className="flex items-center gap-2 text-sm text-slate-600">
          <span className="hidden sm:inline">API</span>
          <StatusBadge state={apiState} />
        </div>
      </div>
    </header>
  );
}
