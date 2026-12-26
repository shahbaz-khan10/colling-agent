"use client";

import Link from "next/link";

import { COLORS, count } from "@/components/analytics/charts";
import type { Query } from "@/components/analytics/filters";
import { Card } from "@/components/Card";
import { useAction } from "@/components/crm/hooks";
import { Empty, Loading, Problem, plainButton, words } from "@/components/crm/ui";
import { Icon, type IconName } from "@/components/Icon";
import { CrmError } from "@/lib/crmClient";
import type { Funnel, Metric, Money, Period } from "@/types/analytics";

export function length(seconds: number): string {
  const s = Math.round(seconds);
  if (s < 60) return `${s} s`;
  if (s < 3600) return `${Math.floor(s / 60)} min ${s % 60} s`;
  return `${count(Math.floor(s / 3600))} h ${Math.floor((s % 3600) / 60)} min`;
}

export const seconds = (ms: number | null) => (ms === null ? "No data" : `${(ms / 1000).toFixed(2)} s`);
export const rate = (value: number | null) => (value === null ? "No data" : `${value}%`);
export const money = (amounts: Money[]) =>
  amounts.map((m) => `${m.currency} ${m.amount.toLocaleString("en-US", { maximumFractionDigits: 2 })}`).join(" + ");

/** One figure. With `metric` also the change since the period before; `upIsGood` decides its colour. */
const TILE_TONES = {
  brand: "bg-brand-50 text-brand-700 ring-brand-200",
  sky: "bg-sky-50 text-sky-700 ring-sky-200",
  emerald: "bg-emerald-50 text-emerald-700 ring-emerald-200",
  amber: "bg-amber-50 text-amber-700 ring-amber-200",
  red: "bg-red-50 text-red-700 ring-red-200",
  violet: "bg-violet-50 text-violet-700 ring-violet-200",
} as const;

export type TileTone = keyof typeof TILE_TONES;

export function Tile({ label, value, note, metric, upIsGood = true, format = count, icon, accent = "brand" }: {
  label: string; value?: string; note?: string; metric?: Metric; upIsGood?: boolean; format?: (value: number) => string;
  icon?: IconName; accent?: TileTone;
}) {
  const change = metric?.change_percent ?? null;
  const tone = !change ? "text-slate-700" : change > 0 === upIsGood ? "text-emerald-700" : "text-red-700";
  return (
    <div className="panel group relative overflow-hidden p-4 transition hover:border-brand-300">
      <span
        className="pointer-events-none absolute -right-10 -top-10 h-24 w-24 rounded-full bg-brand-300/20 blur-2xl transition group-hover:bg-brand-300/35"
        aria-hidden="true"
      />
      <dt className="flex items-start justify-between gap-2 text-xs font-medium uppercase tracking-wider text-slate-500">
        {label}
        {icon && (
          <span className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-lg ring-1 ring-inset ${TILE_TONES[accent]}`}>
            <Icon name={icon} className="h-4 w-4" />
          </span>
        )}
      </dt>
      <dd className="mt-2 font-display text-3xl font-bold tracking-tight text-slate-950">{value ?? (metric ? format(metric.value) : "")}</dd>
      {metric && (
        <dd className="mt-1 text-xs text-slate-500">
          {metric.previous === null ? (
            "No earlier data to compare"
          ) : change === null ? (
            `${format(metric.previous)} in the period before`
          ) : (
            <>
              <span className={`font-medium ${tone}`}>
                {change > 0 ? "▲ +" : change < 0 ? "▼ " : ""}
                {count(change)}%
              </span>{" "}
              from {format(metric.previous)}
            </>
          )}
        </dd>
      )}
      {note && <dd className="mt-1 text-xs text-slate-500">{note}</dd>}
    </div>
  );
}

const day = (value: string | Date, timeZone: string) =>
  new Date(value).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone });

export function PeriodNote({ period, compare = false }: { period: Period; compare?: boolean }) {
  const last = new Date(new Date(period.previous_to).getTime() - 1);
  return (
    <p className="mb-4 text-sm text-slate-600">
      {day(period.first_day, "UTC")} to {day(period.last_day, "UTC")}
      {compare && `, compared with ${day(period.previous_from, period.timezone)} to ${day(last, period.timezone)}`} ({period.timezone} time)
    </p>
  );
}

interface Loaded<T> {
  data: T | null;
  error: string;
  loading: boolean;
  reload: () => Promise<void>;
}

/** Loading and error states; while filters change, the old figures stay visible but pale. */
export function Ready<T>({ load, children }: { load: Loaded<T>; children: (data: T) => React.ReactNode }) {
  if (load.error) return <Problem message={load.error} onRetry={() => void load.reload()} />;
  if (!load.data) return <Loading />;
  return (
    <div aria-busy={load.loading} className={load.loading ? "opacity-50" : ""}>
      {children(load.data)}
    </div>
  );
}

/** Every stage opens the leads behind it. */
export function FunnelCard({ funnel, query }: { funnel: Funnel; query: Query }) {
  const all = funnel.stages[0]?.count ?? 0;
  return (
    <Card title="From new lead to sale">
      {all === 0 ? (
        <Empty>No new leads in this period.</Empty>
      ) : (
        <>
          <ol className="space-y-1">
            {funnel.stages.map((s) => (
              <li key={s.stage}>
                <Link
                  href={query.link("/sales#leads", { stage: s.stage })}
                  title={s.percent_of_previous === null ? undefined : `${s.percent_of_previous}% of the stage before`}
                  className="group block rounded-md px-2 py-1.5 hover:bg-slate-50"
                >
                  <span className="flex items-baseline justify-between text-sm">
                    <span className="text-slate-700 group-hover:underline">{words(s.stage)}</span>
                    <span>
                      <strong className="tabular-nums text-slate-900">{count(s.count)}</strong>
                      <span className="ml-2 inline-block w-12 text-right text-xs tabular-nums text-slate-500">{s.percent_of_new ?? 0}%</span>
                    </span>
                  </span>
                  <span aria-hidden className="mt-1 block h-3">
                    <span className="block h-full rounded-r" style={{ width: `${(100 * s.count) / all}%`, background: COLORS[0] }} />
                  </span>
                </Link>
              </li>
            ))}
          </ol>
          <p className="mt-3 px-2 text-xs text-slate-500">
            The new leads of this period and how far they came. Lost since then: {count(funnel.lost)}.
          </p>
        </>
      )}
    </Card>
  );
}

async function save(params: Record<string, string>): Promise<void> {
  const res = await fetch(`/api/analytics/reports?${new URLSearchParams(params)}`, { cache: "no-store" }).catch(() => null);
  if (!res) throw new CrmError("Could not reach the server.", 0);
  if (!res.ok) {
    const body = (await res.json().catch(() => null)) as { error?: { message?: string } } | null;
    throw new CrmError(body?.error?.message ?? `The export failed (HTTP ${res.status}).`, res.status);
  }
  const url = URL.createObjectURL(await res.blob());
  const a = document.createElement("a");
  a.href = url;
  a.download = /filename="([^"]+)"/.exec(res.headers.get("content-disposition") ?? "")?.[1] ?? `${params.type}.${params.format}`;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

/** Downloads a report with the filters that are active now. */
export function Export({ type, query }: { type: string; query: Query }) {
  const { busy, error, act } = useAction();
  return (
    <div className="flex flex-wrap items-center gap-2">
      {error && <Problem message={error} />}
      {(["csv", "xlsx"] as const).map((format) => (
        <button
          key={format} type="button" disabled={busy} className={plainButton}
          onClick={() => void act(() => save({ ...query.filters, type, format }))}
        >
          <Icon name="download" className="h-4 w-4" />
          {format === "csv" ? "Export CSV" : "Export Excel"}
        </button>
      ))}
    </div>
  );
}
