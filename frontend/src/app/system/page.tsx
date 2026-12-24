import type { Metadata } from "next";
import Link from "next/link";

import { Icon } from "@/components/Icon";
import { PageHeader } from "@/components/PageHeader";
import { StatusPanel } from "@/components/StatusPanel";
import { MODULE_ITEMS } from "@/lib/navigation";

export const metadata: Metadata = { title: "System" };

export default function SystemPage() {
  return (
    <>
      <PageHeader title="System" description="Service health and the modules of the platform." />

      <StatusPanel />

      <section className="mt-8">
        <h2 className="text-sm font-semibold text-slate-900">Modules</h2>
        <p className="mt-1 text-sm text-slate-600">
          These areas are planned and will be enabled in later phases.
        </p>
        <ul className="mt-4 grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
          {MODULE_ITEMS.map((item) => (
            <li key={item.href}>
              <Link
                href={item.href}
                className="flex h-full gap-4 rounded-lg border border-slate-200 bg-surface p-4 hover:border-slate-300 hover:bg-slate-50"
              >
                <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-md bg-slate-100 text-slate-600">
                  <Icon name={item.icon} />
                </div>
                <div className="min-w-0">
                  <div className="flex items-center gap-2">
                    <p className="text-sm font-medium text-slate-900">{item.label}</p>
                    <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-medium uppercase tracking-wide text-slate-500">
                      Planned
                    </span>
                  </div>
                  <p className="mt-1 text-xs text-slate-600">{item.description}</p>
                </div>
              </Link>
            </li>
          ))}
        </ul>
      </section>
    </>
  );
}
