"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

import { Icon } from "@/components/Icon";
import { Logo } from "@/components/Logo";
import { APP_NAME } from "@/lib/config";
import { NAV_GROUPS, NAV_ITEMS } from "@/lib/navigation";

function isActive(pathname: string, href: string): boolean {
  return href === "/" ? pathname === "/" : pathname === href || pathname.startsWith(`${href}/`);
}

export function Sidebar({ onNavigate }: { onNavigate?: () => void }) {
  const pathname = usePathname();

  return (
    <div className="flex h-full flex-col">
      <Link href="/" onClick={onNavigate} className="flex h-16 shrink-0 items-center px-5" aria-label={`${APP_NAME} home`}>
        <Logo size={38} tagline="AI calling console" />
      </Link>

      <nav aria-label="Main" className="flex-1 space-y-5 overflow-y-auto px-3 py-4">
        {NAV_GROUPS.map((group) => (
          <div key={group}>
            <p className="px-3 pb-1.5 font-mono text-[10px] font-medium uppercase tracking-[0.18em] text-slate-400">{group}</p>
            <ul className="space-y-0.5">
              {NAV_ITEMS.filter((item) => item.group === group).map((item) => {
                const active = isActive(pathname, item.href);
                return (
                  <li key={item.href}>
                    <Link
                      href={item.href}
                      onClick={onNavigate}
                      aria-current={active ? "page" : undefined}
                      className={`group relative flex items-center gap-3 rounded-xl px-3 py-2 text-sm font-medium transition-all ${
                        active
                          ? "bg-white text-brand-800 shadow-[0_4px_14px_-6px_rgb(12_149_108/0.35)] ring-1 ring-inset ring-brand-200"
                          : "text-slate-600 hover:bg-white/70 hover:text-slate-900"
                      }`}
                    >
                      {active && (
                        <span className="absolute inset-y-2 left-0 w-0.5 rounded-full bg-gradient-to-b from-brand-400 to-accent-400" aria-hidden="true" />
                      )}
                      <Icon
                        name={item.icon}
                        className={`h-[18px] w-[18px] shrink-0 ${active ? "text-brand-600" : "text-slate-500 group-hover:text-slate-700"}`}
                      />
                      {item.label}
                    </Link>
                  </li>
                );
              })}
            </ul>
          </div>
        ))}
      </nav>

      <div className="m-3 rounded-2xl border border-brand-200 bg-brand-50/70 px-4 py-3">
        <p className="flex items-center gap-2 text-xs font-medium text-slate-700">
          <Icon name="sparkles" className="h-4 w-4 text-brand-600" />
          AI sales agent
        </p>
        <p className="mt-0.5 text-[11px] text-slate-500">Version 0.1.0</p>
      </div>
    </div>
  );
}
