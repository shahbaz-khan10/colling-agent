"use client";

import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";

import { Icon } from "@/components/Icon";
import { Sidebar } from "@/components/Sidebar";
import { StatusProvider } from "@/components/StatusProvider";
import { Topbar } from "@/components/Topbar";

/** Pages with their own full-screen layout (their own sidebar and top bar). */
const FULL_SCREEN = ["/live-calls"];

export function AppShell({ children }: { children: React.ReactNode }) {
  const [mobileOpen, setMobileOpen] = useState(false);
  const pathname = usePathname();

  useEffect(() => {
    if (!mobileOpen) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setMobileOpen(false);
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [mobileOpen]);

  if (FULL_SCREEN.includes(pathname)) return <StatusProvider>{children}</StatusProvider>;

  return (
    <StatusProvider>
      <div className="min-h-full">
        {/* Desktop sidebar */}
        <aside data-shell="sidebar" className="fixed inset-y-0 left-0 z-30 hidden w-64 border-r border-slate-200/70 bg-surface/70 backdrop-blur-xl lg:block">
          <Sidebar />
        </aside>

        {/* Mobile drawer */}
        {mobileOpen && (
          <div className="fixed inset-0 z-40 lg:hidden" role="dialog" aria-modal="true">
            <div className="absolute inset-0 bg-slate-950/30 backdrop-blur-sm" onClick={() => setMobileOpen(false)} />
            <aside className="absolute inset-y-0 left-0 w-64 border-r border-slate-200 bg-surface shadow-2xl">
              <button
                type="button"
                onClick={() => setMobileOpen(false)}
                className="absolute right-2 top-4 rounded-md p-2 text-slate-500 hover:bg-slate-100"
                aria-label="Close navigation"
              >
                <Icon name="close" />
              </button>
              <Sidebar onNavigate={() => setMobileOpen(false)} />
            </aside>
          </div>
        )}

        <div className="flex min-h-full flex-col lg:pl-64">
          <Topbar onMenuClick={() => setMobileOpen(true)} />
          <main className="flex-1 px-4 py-6 sm:px-6 lg:px-8 lg:py-8">
            <div className="mx-auto max-w-7xl">{children}</div>
          </main>
        </div>
      </div>
    </StatusProvider>
  );
}
