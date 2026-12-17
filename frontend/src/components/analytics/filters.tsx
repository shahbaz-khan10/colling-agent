"use client";

import { useSearchParams } from "next/navigation";
import { useState } from "react";

import { useLoad } from "@/components/crm/hooks";
import { input, words } from "@/components/crm/ui";
import { get } from "@/lib/crmClient";
import type { FilterChoices } from "@/types/analytics";
import { LEAD_STATUSES } from "@/types/crm";

const SHARED = ["period", "date_from", "date_to", "product_id", "lead_status", "call_outcome"] as const;
type Params = Record<string, string>;

export type Bucket = "day" | "week" | "month";

/** The filters live in the address, so a view can be reloaded, shared and linked to. */
export function useQuery() {
  const search = useSearchParams();
  const filters: Params = {};
  for (const name of SHARED) {
    const value = search.get(name);
    if (value) filters[name] = value;
  }
  const set = (changes: Params) => {
    // The address itself, not `search`: a second change can come before React shows the first.
    const next = new URLSearchParams(window.location.search);
    for (const [name, value] of Object.entries(changes)) {
      if (value) next.set(name, value);
      else next.delete(name);
    }
    window.history.replaceState(null, "", next.size ? `?${next}` : window.location.pathname);
  };
  const bucket = search.get("bucket");
  return {
    filters,
    key: JSON.stringify(filters),
    bucket: (bucket === "week" || bucket === "month" ? bucket : "day") as Bucket,
    get: (name: string) => search.get(name) ?? "",
    set,
    reset: () => set(Object.fromEntries(SHARED.map((name) => [name, ""]))),
    /** A link to another page that keeps the filters. */
    link: (path: string, extra: Params = {}) => {
      const q = new URLSearchParams({ ...filters, ...extra });
      const [page, hash] = path.split("#");
      return `${page}${q.size ? `?${q}` : ""}${hash ? `#${hash}` : ""}`;
    },
  };
}

export type Query = ReturnType<typeof useQuery>;

export function Choose({ label, value, onChange, options }: {
  label: string; value: string; onChange: (value: string) => void; options: [string, string][];
}) {
  return (
    <select aria-label={label} value={value} onChange={(e) => onChange(e.target.value)} className={`${input} sm:w-auto sm:max-w-56`}>
      {options.map(([v, text]) => (
        <option key={v} value={v}>
          {text}
        </option>
      ))}
    </select>
  );
}

const iso = (d: Date) => new Date(d.getTime() - d.getTimezoneOffset() * 60_000).toISOString().slice(0, 10);

function Dates({ query }: { query: Query }) {
  const [draft, setDraft] = useState({ date_from: query.get("date_from"), date_to: query.get("date_to") });
  const change = (name: keyof typeof draft, e: React.ChangeEvent<HTMLInputElement>) => {
    const next = { ...draft, [name]: e.target.value };
    setDraft(next);
    // While somebody types, the year can be 0002 for a moment.
    if (next.date_from >= "2000-01-01" && next.date_to && next.date_from <= next.date_to) query.set(next);
  };
  return (
    <div className="flex flex-wrap items-center gap-2 text-sm text-slate-600">
      <input
        type="date" aria-label="First day" value={draft.date_from} max={iso(new Date())}
        onChange={(e) => change("date_from", e)} className={`${input} w-auto`}
      />
      to
      <input
        type="date" aria-label="Last day" value={draft.date_to} min={draft.date_from}
        onChange={(e) => change("date_to", e)} className={`${input} w-auto`}
      />
      {draft.date_to && draft.date_from > draft.date_to && (
        <span role="alert" className="text-red-700">
          The first day is after the last day.
        </span>
      )}
    </div>
  );
}

/** One row above everything it filters. */
export function FilterBar({ query, buckets = false }: { query: Query; buckets?: boolean }) {
  const { data } = useLoad("filters", () => get<FilterChoices>("analytics/filters"));
  const period = query.get("period") || "30d";
  const changePeriod = (value: string) => {
    if (value !== "custom") return query.set({ period: value === "30d" ? "" : value, date_from: "", date_to: "" });
    const today = new Date();
    query.set({ period: "custom", date_from: iso(new Date(today.getTime() - 29 * 86_400_000)), date_to: iso(today) });
  };
  /** The chosen value stays visible while the list loads, or when it is not in it. */
  const options = (all: string, list: FilterChoices["products"], value: string): [string, string][] => [
    ["", all],
    ...(value && !list.some((o) => o.value === value) ? [[value, data ? "Unknown" : "Loading…"] as [string, string]] : []),
    ...list.map((o): [string, string] => [o.value, o.label]),
  ];
  return (
    <div role="group" aria-label="Filters" className="mb-6 flex flex-col gap-2 sm:flex-row sm:flex-wrap sm:items-center">
      <Choose
        label="Period" value={period} onChange={changePeriod}
        options={[["today", "Today"], ["7d", "Last 7 days"], ["30d", "Last 30 days"], ["month", "This month"], ["custom", "Custom dates"]]}
      />
      {period === "custom" && <Dates query={query} />}
      <Choose
        label="Product" value={query.get("product_id")} onChange={(v) => query.set({ product_id: v })}
        options={options("All products", data?.products ?? [], query.get("product_id"))}
      />
      <Choose
        label="Lead status" value={query.get("lead_status")} onChange={(v) => query.set({ lead_status: v })}
        options={[["", "Any lead status"], ...LEAD_STATUSES.map((s): [string, string] => [s, words(s)])]}
      />
      <Choose
        label="Call outcome" value={query.get("call_outcome")} onChange={(v) => query.set({ call_outcome: v })}
        options={options("Any call outcome", data?.call_outcomes ?? [], query.get("call_outcome"))}
      />
      {buckets && (
        <Choose
          label="Group by" value={query.bucket} onChange={(v) => query.set({ bucket: v === "day" ? "" : v })}
          options={[["day", "By day"], ["week", "By week"], ["month", "By month"]]}
        />
      )}
      {Object.keys(query.filters).length > 0 && (
        <button type="button" onClick={query.reset} className="text-sm font-medium text-brand-600 hover:underline">
          Clear filters
        </button>
      )}
    </div>
  );
}
