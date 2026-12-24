"use client";

import Link from "next/link";
import { useEffect, useRef } from "react";

import { Icon } from "@/components/Icon";
import type { CustomerRef } from "@/types/crm";

export const input =
  "w-full rounded-lg border border-slate-300 bg-slate-50 px-3 py-2 text-sm text-slate-900 transition-colors placeholder:text-slate-400 focus:border-brand-500 focus:outline-none focus:ring-2 focus:ring-brand-500/30";
export const button =
  "inline-flex items-center justify-center gap-2 rounded-lg bg-gradient-to-r from-brand-600 to-brand-500 px-3.5 py-2 text-sm font-semibold text-white shadow-[0_6px_20px_-6px_rgb(108_92_246/0.7)] transition hover:brightness-110 disabled:opacity-50";
export const plainButton =
  "inline-flex items-center justify-center gap-2 rounded-lg border border-slate-300 bg-slate-100/60 px-3.5 py-2 text-sm font-medium text-slate-800 transition hover:border-slate-400 hover:bg-slate-100 disabled:opacity-50";

export const words = (value: string) => {
  const text = value.replaceAll("_", " ");
  return text.charAt(0).toUpperCase() + text.slice(1);
};

export function when(value: string | null): string {
  if (!value) return "Never";
  return new Date(value).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

export function duration(seconds: number | null): string {
  if (seconds === null) return "Not ended";
  const s = Math.round(seconds);
  return s < 60 ? `${s} s` : `${Math.floor(s / 60)} min ${s % 60} s`;
}

export const customerName = (c: CustomerRef) => c.full_name ?? c.phone_number ?? c.company ?? "Unknown name";

/** For <input type="datetime-local">, in the user's own time zone. */
export function toLocalInput(value: string | Date): string {
  const d = new Date(value);
  return new Date(d.getTime() - d.getTimezoneOffset() * 60_000).toISOString().slice(0, 16);
}

const TONES: Record<string, string> = {
  new: "bg-slate-100 text-slate-700",
  contacted: "bg-sky-50 text-sky-800",
  interested: "bg-amber-50 text-amber-800",
  qualified: "bg-brand-50 text-brand-700",
  follow_up: "bg-violet-50 text-violet-800",
  converted: "bg-emerald-50 text-emerald-800",
  completed: "bg-emerald-50 text-emerald-800",
  pending: "bg-sky-50 text-sky-800",
  overdue: "bg-red-50 text-red-700",
  lost: "bg-red-50 text-red-700",
  failed: "bg-red-50 text-red-700",
};

export function Pill({ value }: { value: string }) {
  return (
    <span className={`whitespace-nowrap rounded-full px-2 py-0.5 text-xs font-medium ring-1 ring-inset ring-white/5 ${TONES[value] ?? "bg-slate-100 text-slate-700"}`}>
      {words(value)}
    </span>
  );
}

export function Field({ label, children, hint }: { label: string; children: React.ReactNode; hint?: string }) {
  return (
    <label className="block text-sm">
      <span className="mb-1 block font-medium text-slate-700">{label}</span>
      {children}
      {hint && <span className="mt-1 block text-xs text-slate-500">{hint}</span>}
    </label>
  );
}

export function Loading() {
  return (
    <p role="status" className="py-10 text-center text-sm text-slate-500">
      Loading…
    </p>
  );
}

export function Empty({ children }: { children: React.ReactNode }) {
  return <p className="py-8 text-center text-sm text-slate-500">{children}</p>;
}

export function Problem({ message, onRetry }: { message: string; onRetry?: () => void }) {
  return (
    <div role="alert" className="flex items-center justify-between gap-3 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800">
      <span className="break-words">{message}</span>
      {onRetry && (
        <button type="button" onClick={onRetry} className="shrink-0 font-medium underline">
          Try again
        </button>
      )}
    </div>
  );
}

export const PAGE_SIZE = 25;

export function Pager({ offset, total, onChange }: { offset: number; total: number; onChange: (offset: number) => void }) {
  if (total <= PAGE_SIZE && offset === 0) return null;
  return (
    <nav aria-label="Pages" className="mt-4 flex items-center justify-between text-sm text-slate-600">
      <span>
        {Math.min(offset + 1, total)}–{Math.min(offset + PAGE_SIZE, total)} of {total}
      </span>
      <span className="flex gap-2">
        <button type="button" className={plainButton} disabled={offset === 0} onClick={() => onChange(Math.max(0, offset - PAGE_SIZE))}>
          Previous
        </button>
        <button type="button" className={plainButton} disabled={offset + PAGE_SIZE >= total} onClick={() => onChange(offset + PAGE_SIZE)}>
          Next
        </button>
      </span>
    </nav>
  );
}

export function CustomerLink({ customer }: { customer: CustomerRef | null }) {
  if (!customer) return <span className="text-slate-500">Unknown caller</span>;
  return (
    <Link href={`/customers/${customer.id}`} className="font-medium text-slate-900 hover:text-brand-700 hover:underline">
      {customerName(customer)}
    </Link>
  );
}

/** The browser's own dialog: focus stays inside and Escape closes it. */
export function Dialog({ title, onClose, children }: { title: string; onClose: () => void; children: React.ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = ref.current;
    dialog?.showModal();
    return () => dialog?.close();
  }, []);
  return (
    <dialog
      ref={ref}
      aria-label={title}
      onCancel={(e) => {
        e.preventDefault();
        onClose();
      }}
      className="m-auto max-h-[90vh] w-[min(36rem,calc(100vw-2rem))] overflow-y-auto rounded-lg p-0 shadow-xl backdrop:bg-black/60"
    >
      <div className="flex items-center justify-between border-b border-slate-200 px-5 py-3">
        <h2 className="text-sm font-semibold text-slate-900">{title}</h2>
        <button type="button" onClick={onClose} aria-label="Close" className="rounded-md p-1 text-slate-500 hover:bg-slate-100">
          <Icon name="close" />
        </button>
      </div>
      <div className="p-5">{children}</div>
    </dialog>
  );
}
