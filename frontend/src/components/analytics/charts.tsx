"use client";

import { useEffect, useRef, useState } from "react";

import type { Bucket } from "@/components/analytics/filters";
import { Empty } from "@/components/crm/ui";
import type { Count } from "@/types/analytics";

/** Checked for colour-blind readers; always used in this order. */
export const COLORS = ["#13ab7b", "#e2a62a", "#13a6b8", "#8b5cf6"] as const;
const GRID = "var(--color-slate-200)";
const HEIGHT = 240;
const PAD = { top: 12, right: 14, bottom: 26, left: 46 };

export const count = (n: number) => n.toLocaleString("en-US");

/** Buckets are calendar days, not moments: no time zone may shift them. */
export function dayLabel(start: string, bucket: Bucket, long = false): string {
  const [y, m, d] = start.split("-").map(Number);
  const date = new Date(y, m - 1, d);
  if (bucket === "month") return date.toLocaleDateString("en-GB", { month: long ? "long" : "short", year: "numeric" });
  const text = date.toLocaleDateString("en-GB", { day: "numeric", month: "short", ...(long ? { year: "numeric" } : {}) });
  return bucket === "week" && long ? `Week from ${text}` : text;
}

function ticks(max: number, whole: boolean): number[] {
  if (max <= 0) return [0, 1];
  const raw = max / 4;
  const power = 10 ** Math.floor(Math.log10(raw));
  let step = ([1, 2, 2.5, 5, 10].find((m) => m * power >= raw) ?? 10) * power;
  if (whole) step = Math.max(1, Math.ceil(step));
  const out = [0];
  while (out[out.length - 1] < max) out.push(Number((out.length * step).toFixed(6)));
  return out;
}

export interface Series<P> {
  label: string;
  value: (point: P) => number | null;
}

interface ChartProps<P> {
  title: string;
  points: P[];
  series: Series<P>[];
  bucket: Bucket;
  kind: "columns" | "lines";
  format?: (value: number) => string;
  /** The axis has only whole numbers (counts). */
  whole?: boolean;
  empty: string;
}

/** Counts or times per day, week or month, with a reading line and the same figures as a table. */
export function TimeChart<P extends { start: string }>({ title, points, series, bucket, kind, format = count, whole = true, empty }: ChartProps<P>) {
  const box = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  const [at, setAt] = useState<number | null>(null);
  useEffect(() => {
    if (!box.current) return;
    const watch = new ResizeObserver(([entry]) => setWidth(entry.contentRect.width));
    watch.observe(box.current);
    return () => watch.disconnect();
  }, []);

  const values = points.map((p) => series.map((s) => s.value(p)));
  const hasData = values.some((row) => row.some((v) => v !== null && (v > 0 || !whole)));
  const heightOf = (row: (number | null)[]) =>
    kind === "columns" ? row.reduce<number>((sum, v) => sum + (v ?? 0), 0) : Math.max(0, ...row.map((v) => v ?? 0));
  const scale = ticks(Math.max(0, ...values.map(heightOf)), whole);
  const top = scale[scale.length - 1];
  const plotW = Math.max(0, width - PAD.left - PAD.right);
  const plotH = HEIGHT - PAD.top - PAD.bottom;
  const band = points.length ? plotW / points.length : 0;
  const x = (i: number) => PAD.left + band * (i + 0.5);
  const y = (v: number) => PAD.top + plotH * (1 - v / top);
  const every = Math.max(1, Math.ceil(points.length / Math.max(1, Math.floor(plotW / 68))));
  const shown = at !== null && at < points.length ? at : null;

  const follow = (e: React.PointerEvent<SVGSVGElement>) => {
    const left = e.clientX - e.currentTarget.getBoundingClientRect().left - PAD.left;
    if (band) setAt(Math.min(points.length - 1, Math.max(0, Math.floor(left / band))));
  };
  const keys = (e: React.KeyboardEvent) => {
    if (e.key === "Escape") setAt(null);
    const moves: Record<string, number> = {
      ArrowLeft: (shown ?? points.length) - 1, ArrowRight: (shown ?? -1) + 1, Home: 0, End: points.length - 1,
    };
    if (!(e.key in moves)) return;
    e.preventDefault();
    setAt(Math.min(points.length - 1, Math.max(0, moves[e.key])));
  };

  return (
    <div>
      {series.length > 1 && hasData && (
        <ul className="mb-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-slate-600">
          {series.map((s, i) => (
            <li key={s.label} className="flex items-center gap-1.5">
              <span aria-hidden className={kind === "lines" ? "h-0.5 w-4 rounded" : "h-2.5 w-2.5 rounded-sm"} style={{ background: COLORS[i] }} />
              {s.label}
            </li>
          ))}
        </ul>
      )}
      <div ref={box} className="relative">
        {!hasData && <Empty>{empty}</Empty>}
        {hasData && width > 0 && (
          <svg
            width={width} height={HEIGHT} role="img" tabIndex={0} className="block touch-pan-y rounded outline-offset-2"
            aria-label={`${title}. Use the arrow keys to read the values, or open the table below.`}
            onPointerMove={follow} onPointerDown={follow} onPointerLeave={() => setAt(null)} onKeyDown={keys} onBlur={() => setAt(null)}
          >
            {scale.map((t) => (
              <g key={t}>
                <line x1={PAD.left} x2={width - PAD.right} y1={y(t)} y2={y(t)} stroke={GRID} />
                <text x={PAD.left - 8} y={y(t) + 4} textAnchor="end" className="fill-slate-500 text-[11px] tabular-nums">
                  {format(t)}
                </text>
              </g>
            ))}
            {points.map(
              (p, i) =>
                i % every === 0 && (
                  <text key={p.start} x={x(i)} y={HEIGHT - 8} textAnchor="middle" className="fill-slate-500 text-[11px]">
                    {dayLabel(p.start, bucket)}
                  </text>
                ),
            )}
            {shown !== null && <line x1={x(shown)} x2={x(shown)} y1={PAD.top} y2={PAD.top + plotH} stroke="var(--color-slate-400)" />}
            {kind === "columns"
              ? values.map((row, i) => (
                  <Column key={points[i].start} row={row} x={x(i)} width={Math.min(24, Math.max(1, band * 0.7))} y={y} strong={shown === i} />
                ))
              : series.map((s, j) => <Line key={s.label} values={values.map((row) => row[j])} color={COLORS[j]} x={x} y={y} />)}
            {kind === "lines" &&
              shown !== null &&
              values[shown].map(
                (v, j) => v !== null && <circle key={series[j].label} cx={x(shown)} cy={y(v)} r={4.5} fill={COLORS[j]} stroke="#fff" strokeWidth={2} />,
              )}
          </svg>
        )}
        {hasData && shown !== null && (
          <div
            role="status"
            className="pointer-events-none absolute top-2 z-10 whitespace-nowrap rounded-md border border-slate-200 bg-surface px-3 py-2 text-xs shadow-lg"
            style={x(shown) > width / 2 ? { right: width - x(shown) + 12 } : { left: x(shown) + 12 }}
          >
            <p className="mb-1 text-slate-500">{dayLabel(points[shown].start, bucket, true)}</p>
            {series.map((s, j) => (
              <p key={s.label} className="flex items-center gap-2">
                <span aria-hidden className="h-0.5 w-3 rounded" style={{ background: COLORS[j] }} />
                <strong className="tabular-nums text-slate-900">{show(values[shown][j], format)}</strong>
                <span className="text-slate-600">{s.label}</span>
              </p>
            ))}
          </div>
        )}
      </div>
      {hasData && (
        <details className="mt-2 text-sm">
          <summary className="cursor-pointer text-xs font-medium text-slate-600 hover:text-slate-900">Show as table</summary>
          <div className="relative mt-2 max-h-72 overflow-auto">
            <table className="w-full text-left text-xs">
              <thead className="sticky top-0 bg-surface text-slate-500">
                <tr>
                  {["Date", ...series.map((s) => s.label)].map((h) => (
                    <th key={h} scope="col" className="py-1.5 pr-4 font-medium">
                      {h}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {points.map((p, i) => (
                  <tr key={p.start}>
                    <td className="whitespace-nowrap py-1.5 pr-4">{dayLabel(p.start, bucket, true)}</td>
                    {values[i].map((v, j) => (
                      <td key={series[j].label} className="py-1.5 pr-4 tabular-nums">
                        {show(v, format)}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </details>
      )}
    </div>
  );
}

const show = (value: number | null, format: (value: number) => string) => (value === null ? "No data" : format(value));

function Column({ row, x, width, y, strong }: {
  row: (number | null)[]; x: number; width: number; y: (v: number) => number; strong: boolean;
}) {
  const last = row.reduce<number>((found, v, i) => (v ? i : found), -1);
  const left = x - width / 2;
  return (
    <g opacity={strong ? 0.8 : 1}>
      {row.map((v, i) => {
        if (!v) return null;
        const below = row.slice(0, i).reduce<number>((sum, n) => sum + (n ?? 0), 0);
        const bottom = y(below) - (below > 0 ? 2 : 0); // white gap between the parts
        const up = Math.min(bottom - 1, y(below + v));
        const r = i === last ? Math.min(4, width / 2, bottom - up) : 0;
        return (
          <path
            key={i} fill={COLORS[i]}
            d={`M${left},${bottom}V${up + r}Q${left},${up} ${left + r},${up}H${left + width - r}Q${left + width},${up} ${left + width},${up + r}V${bottom}Z`}
          />
        );
      })}
    </g>
  );
}

/** Days without a measurement leave a gap; they are not zero. */
function Line({ values, color, x, y }: { values: (number | null)[]; color: string; x: (i: number) => number; y: (v: number) => number }) {
  const parts: [number, number][][] = [];
  values.forEach((v, i) => {
    if (v === null) return;
    if (i === 0 || values[i - 1] === null) parts.push([]);
    parts[parts.length - 1].push([x(i), y(v)]);
  });
  return (
    <g>
      {parts.map((part) =>
        part.length === 1 ? (
          <circle key={part[0][0]} cx={part[0][0]} cy={part[0][1]} r={4} fill={color} stroke="#fff" strokeWidth={2} />
        ) : (
          <path
            key={part[0][0]} d={`M${part.map((p) => p.join(",")).join("L")}`}
            fill="none" stroke={color} strokeWidth={2} strokeLinejoin="round" strokeLinecap="round"
          />
        ),
      )}
    </g>
  );
}

/** Named amounts, largest first. The numbers are always visible, so there is no separate table. */
export function Bars({ items, name = (key) => key, empty }: { items: Count[]; name?: (key: string) => string; empty: string }) {
  if (!items.length) return <Empty>{empty}</Empty>;
  const most = Math.max(...items.map((i) => i.count));
  const all = items.reduce((sum, i) => sum + i.count, 0);
  return (
    <ul className="space-y-3 text-sm">
      {items.map((item) => (
        <li key={item.key} title={`${Math.round((100 * item.count) / all)}% of ${count(all)}`} className="group">
          <span className="block break-words text-slate-700">{name(item.key)}</span>
          <span className="mt-1 grid grid-cols-[minmax(0,1fr)_3.5rem] items-center gap-2">
            <span className="flex items-center gap-2">
              <span
                aria-hidden className="h-3 min-w-0.5 rounded-r group-hover:opacity-80"
                style={{ width: `${(100 * item.count) / most}%`, background: COLORS[0] }}
              />
            </span>
            <span className="text-right font-medium tabular-nums text-slate-900">{count(item.count)}</span>
          </span>
        </li>
      ))}
    </ul>
  );
}
