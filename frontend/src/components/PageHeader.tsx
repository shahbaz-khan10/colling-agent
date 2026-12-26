"use client";

import { usePathname } from "next/navigation";

import { NAV_ITEMS } from "@/lib/navigation";

/** The page title with a small mono label above it (the section it belongs to). */
export function PageHeader({
  title,
  description,
  actions,
}: {
  title: string;
  description?: string;
  actions?: React.ReactNode;
}) {
  const pathname = usePathname();
  const section = NAV_ITEMS.find((item) => (item.href === "/" ? pathname === "/" : pathname.startsWith(item.href)));

  return (
    <div className="mb-8 flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
      <div>
        {section && (
          <span className="eyebrow mb-3">
            <span className="h-1.5 w-1.5 rounded-full bg-brand-500" aria-hidden="true" />
            {section.group}
          </span>
        )}
        <h1 className="font-display text-4xl font-bold tracking-tight text-slate-950">{title}</h1>
        {description && <p className="mt-2 max-w-3xl text-[15px] leading-relaxed text-slate-600">{description}</p>}
      </div>
      {actions && <div className="flex gap-2">{actions}</div>}
    </div>
  );
}
