"use client";

import { usePathname } from "next/navigation";

import { Icon } from "@/components/Icon";
import { StatusBadge } from "@/components/StatusBadge";
import { ThemeToggle } from "@/components/ThemeToggle";
import { useSystemStatus } from "@/components/StatusProvider";
import { NAV_ITEMS } from "@/lib/navigation";

function section(pathname: string) {
  return NAV_ITEMS.find((item) => (item.href === "/" ? pathname === "/" : pathname === item.href || pathname.startsWith(`${item.href}/`)));
}

export function Topbar({ onMenuClick }: { onMenuClick: () => void }) {
  const { report, loading } = useSystemStatus();
  const apiState = report ? report.backend.status : loading ? "checking" : "unknown";
  const environment = report?.system?.environment;
  const current = section(usePathname());

  return (
    <header data-shell="topbar" className="sticky top-0 z-20 flex h-16 shrink-0 items-center gap-4 border-b border-slate-200/70 bg-canvas/70 px-4 backdrop-blur-xl sm:px-6 lg:px-8">
      <button
        type="button"
        onClick={onMenuClick}
        className="-ml-1 rounded-lg p-2 text-slate-600 hover:bg-slate-100 lg:hidden"
        aria-label="Open navigation"
      >
        <Icon name="menu" />
      </button>

      {current && (
        <div className="hidden min-w-0 items-center gap-2 text-sm sm:flex">
          <span className="text-slate-500">{current.group}</span>
          <span className="text-slate-400" aria-hidden="true">/</span>
          <span className="truncate font-medium text-slate-900">{current.label}</span>
        </div>
      )}

      <div className="flex flex-1 items-center justify-end gap-3">
        {environment && (
          <span className="hidden rounded-full border border-amber-200 bg-amber-50 px-2.5 py-0.5 text-[11px] font-semibold uppercase tracking-wider text-amber-700 sm:inline">
            {environment}
          </span>
        )}
        <div className="flex items-center gap-2 text-sm text-slate-500">
          <span className="hidden sm:inline">API</span>
          <StatusBadge state={apiState} />
        </div>
        <ThemeToggle />
      </div>
    </header>
  );
}
