"use client";

import Link from "next/link";
import { useState } from "react";

import { Card } from "@/components/Card";
import { useSession } from "@/components/crm/SignedIn";
import { FollowUpForm } from "@/components/crm/forms";
import { useAction, useDelayed, useLoad } from "@/components/crm/hooks";
import {
  CustomerLink, Dialog, Empty, Loading, PAGE_SIZE, Pager, Pill, Problem, duration, input, when, words,
} from "@/components/crm/ui";
import { get, put } from "@/lib/crmClient";
import type { Activity, Call, CallDetail, CallReview, FollowUp, Lead, Page } from "@/types/crm";

/** Search text, filters and the page of a list. Every change starts at the first page. */
export function useFilters(initial: Record<string, string>) {
  const [state, setState] = useState({ ...initial, q: "", offset: 0 } as Record<string, string | number>);
  const q = useDelayed(state.q);
  return {
    value: (name: string) => String(state[name] ?? ""),
    set: (name: string, value: string) => setState((s) => ({ ...s, [name]: value, offset: 0 })),
    offset: Number(state.offset),
    setOffset: (offset: number) => setState((s) => ({ ...s, offset })),
    params: { ...state, q, limit: PAGE_SIZE } as Record<string, string | number>,
    active: Object.entries(state).some(([k, v]) => k !== "offset" && v !== (initial[k] ?? "")),
  };
}

type Filters = ReturnType<typeof useFilters>;

export function Search({ filters, label }: { filters: Filters; label: string }) {
  return (
    <input
      type="search" aria-label={label} placeholder={label} value={filters.value("q")}
      onChange={(e) => filters.set("q", e.target.value)} className={`${input} sm:max-w-xs`}
    />
  );
}

export function Select({ filters, name, label, options }: { filters: Filters; name: string; label: string; options: [string, string][] }) {
  return (
    <select aria-label={label} value={filters.value(name)} onChange={(e) => filters.set(name, e.target.value)} className={`${input} sm:w-auto`}>
      {options.map(([value, text]) => (
        <option key={value} value={value}>
          {text}
        </option>
      ))}
    </select>
  );
}

interface Loaded<T> {
  data: Page<T> | null;
  error: string;
  loading: boolean;
  reload: () => Promise<void>;
}

/** Loading, error and empty states, then the rows with a pager. */
export function Listing<T>({ list, filters, empty, children }: {
  list: Loaded<T>; filters?: Filters; empty: string; children: (items: T[]) => React.ReactNode;
}) {
  if (list.error) return <Problem message={list.error} onRetry={() => void list.reload()} />;
  if (!list.data) return <Loading />;
  if (list.data.items.length === 0 && !filters?.offset) return <Empty>{filters?.active ? "Nothing matches the filter." : empty}</Empty>;
  return (
    <div aria-busy={list.loading} className={list.loading ? "opacity-60" : ""}>
      <div className="relative overflow-x-auto">{children(list.data.items)}</div>
      {filters && <Pager offset={filters.offset} total={list.data.total} onChange={filters.setOffset} />}
    </div>
  );
}

export function Table({ head, children }: { head: string[]; children: React.ReactNode }) {
  return (
    <table className="w-full text-left text-sm">
      <thead className="border-b border-slate-200 text-xs text-slate-500">
        <tr>
          {head.map((h) => (
            <th key={h} scope="col" className="whitespace-nowrap py-2 pr-4 font-medium">
              {h}
            </th>
          ))}
        </tr>
      </thead>
      <tbody className="divide-y divide-slate-100">{children}</tbody>
    </table>
  );
}

const cell = "py-2.5 pr-4 align-top";

export function LeadTable({ leads, withCustomer = true }: { leads: Lead[]; withCustomer?: boolean }) {
  const { nameOf } = useSession();
  return (
    <Table head={[...(withCustomer ? ["Customer"] : []), "Interested in", "Status", "Score", "Assigned to", "Last activity", "Details"]}>
      {leads.map((lead) => (
        <tr key={lead.id}>
          {withCustomer && (
            <td className={cell}>
              <CustomerLink customer={lead.customer} />
            </td>
          )}
          <td className={cell}>{lead.product_name ?? <span className="text-slate-500">Not known</span>}</td>
          <td className={cell}>
            <Pill value={lead.status} />
          </td>
          <td className={`${cell} tabular-nums`}>{lead.score}</td>
          <td className={`${cell} whitespace-nowrap`}>{nameOf(lead.assigned_to)}</td>
          <td className={`${cell} whitespace-nowrap`}>{when(lead.last_activity_at)}</td>
          <td className={cell}>
            <Link href={`/leads/${lead.id}`} className="font-medium text-brand-600 hover:underline">
              Open<span className="sr-only"> lead</span>
            </Link>
          </td>
        </tr>
      ))}
    </Table>
  );
}

export function CallTable({ calls, withCustomer = true }: { calls: Call[]; withCustomer?: boolean }) {
  const [open, setOpen] = useState<string | null>(null);
  return (
    <>
      <Table head={[...(withCustomer ? ["Customer"] : []), "Started", "Direction", "Length", "Outcome", "Summary"]}>
        {calls.map((call) => (
          <tr key={call.id}>
            {withCustomer && (
              <td className={cell}>
                <CustomerLink customer={call.customer} />
                {call.customer?.full_name && <span className="block text-xs text-slate-500">{call.phone_number}</span>}
              </td>
            )}
            <td className={`${cell} whitespace-nowrap`}>
              <button type="button" onClick={() => setOpen(call.id)} className="font-medium text-brand-600 hover:underline">
                {when(call.started_at)}
              </button>
            </td>
            <td className={cell}>{call.direction === "inbound" ? "Incoming" : "Outgoing"}</td>
            <td className={`${cell} whitespace-nowrap tabular-nums`}>{duration(call.duration_s)}</td>
            <td className={cell}>{words(call.outcome ?? call.status)}</td>
            <td className={`${cell} min-w-56 text-slate-600`}>{call.summary ?? ""}</td>
          </tr>
        ))}
      </Table>
      {open && <CallDialog id={open} onClose={() => setOpen(null)} />}
    </>
  );
}

function CallDialog({ id, onClose }: { id: string; onClose: () => void }) {
  const { data: call, error, reload } = useLoad(id, () => get<CallDetail>(`crm/calls/${id}`));
  return (
    <Dialog title="Call" onClose={onClose}>
      {error ? (
        <Problem message={error} onRetry={() => void reload()} />
      ) : !call ? (
        <Loading />
      ) : (
        <div className="space-y-4 text-sm">
          <Facts
            rows={[
              ["Started", when(call.started_at)],
              ["Ended", call.ended_at ? when(call.ended_at) : "Not ended"],
              ["Length", duration(call.duration_s)],
              ["Number", call.phone_number],
              ["Status", words(call.status)],
              ["Outcome", words(call.outcome ?? "none")],
              ["Hand-over to a person", words(call.handoff_status) + (call.handoff_reason ? `: ${call.handoff_reason}` : "")],
              ["Summary", call.summary ?? "None"],
            ]}
          />
          {call.review && <CallQuality review={call.review} />}
          <h3 className="font-semibold">What was said</h3>
          {call.transcript.length === 0 && <p className="text-slate-500">No transcript.</p>}
          <ol className="space-y-2">
            {call.transcript.map((line, i) => (
              <li key={i} className={`rounded-md px-3 py-2 ${line.role === "customer" ? "bg-brand-50" : "bg-slate-50"}`}>
                <span className="block text-xs font-medium text-slate-500">{line.role === "customer" ? "Customer" : "AI agent"}</span>
                {line.text}
              </li>
            ))}
          </ol>
        </div>
      )}
    </Dialog>
  );
}

const CHECKS: Record<string, string> = {
  name_use: "Used the name a few times",
  correct_facts: "Only correct facts",
  one_question: "One question at a time",
  closing_attempt: "Offered a next step",
  polite: "Polite",
};

function CallQuality({ review }: { review: CallReview }) {
  return (
    <section aria-label="Call quality" className="space-y-3">
      <h3 className="font-semibold">
        Call quality: <span className="tabular-nums">{review.score}</span>/100
      </h3>
      <ul className="grid gap-1 sm:grid-cols-2">
        {Object.entries(review.checks).map(([key, ok]) => (
          <li key={key} className={ok ? "text-emerald-700" : "text-red-700"}>
            {ok ? "✓" : "✗"} {CHECKS[key] ?? words(key)}
          </li>
        ))}
      </ul>
      <Facts
        rows={[
          ["Need", review.need.length ? review.need.join("; ") : "Not mentioned"],
          ["Budget", review.budget ?? "Not mentioned"],
          ["Objections", review.objections.length ? review.objections.join(", ") : "None"],
          ["Outcome", words(review.outcome ?? "none")],
          ["Next step", review.next_step ?? "None agreed"],
        ]}
      />
      {review.weak_replies.length > 0 && (
        <div>
          <h4 className="font-medium">Weak replies</h4>
          <ul className="mt-1 space-y-2">
            {review.weak_replies.map((w, i) => (
              <li key={i} className="rounded-md border border-amber-200 bg-amber-50 px-3 py-2">
                <span className="block text-xs font-medium text-amber-800">{w.reasons.join(", ")}</span>
                {w.text}
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}

export function Facts({ rows }: { rows: [string, React.ReactNode][] }) {
  return (
    <dl className="grid gap-x-4 gap-y-2 text-sm sm:grid-cols-[minmax(0,1fr)_minmax(0,2fr)]">
      {rows.map(([name, value]) => (
        <div key={name} className="contents">
          <dt className="text-slate-500">{name}</dt>
          <dd className="mb-1 whitespace-pre-wrap break-words text-slate-900 sm:mb-0">{value}</dd>
        </div>
      ))}
    </dl>
  );
}

export function FollowUpTable({ items, withCustomer = true, onChanged }: { items: FollowUp[]; withCustomer?: boolean; onChanged: () => void }) {
  const { nameOf, refreshReminders } = useSession();
  const { busy, error, act } = useAction();
  const [editing, setEditing] = useState<FollowUp | null>(null);
  const done = () => {
    onChanged();
    refreshReminders();
  };
  const change = async (f: FollowUp, status: FollowUp["status"]) => {
    if (await act(() => put(`crm/followups/${f.id}`, { status }))) done();
  };
  const link = "font-medium text-brand-600 hover:underline disabled:opacity-50";
  return (
    <>
      {error && <Problem message={error} />}
      <Table head={["Due", ...(withCustomer ? ["Customer"] : []), "How", "Notes", "Assigned to", "Status", "Change"]}>
        {items.map((f) => (
          <tr key={f.id}>
            <td className={`${cell} whitespace-nowrap ${f.overdue ? "font-medium text-red-700" : ""}`}>{when(f.due_at)}</td>
            {withCustomer && (
              <td className={cell}>
                <CustomerLink customer={f.customer} />
              </td>
            )}
            <td className={cell}>{words(f.kind)}</td>
            <td className={`${cell} ${f.notes ? "min-w-40" : ""} text-slate-600`}>{f.notes}</td>
            <td className={`${cell} whitespace-nowrap`}>{nameOf(f.assigned_to)}</td>
            <td className={cell}>
              <Pill value={f.overdue ? "overdue" : f.status} />
            </td>
            <td className={cell}>
              <span className={`flex gap-x-3 ${withCustomer ? "" : "flex-col items-start"}`}>
                {f.status === "pending" ? (
                  <>
                    <button type="button" disabled={busy} className={link} onClick={() => void change(f, "completed")}>
                      Complete
                    </button>
                    <button type="button" disabled={busy} className={link} onClick={() => setEditing(f)}>
                      Edit
                    </button>
                    <button type="button" disabled={busy} className={link} onClick={() => void change(f, "cancelled")}>
                      Cancel
                    </button>
                  </>
                ) : (
                  <button type="button" disabled={busy} className={link} onClick={() => void change(f, "pending")}>
                    Reopen
                  </button>
                )}
              </span>
            </td>
          </tr>
        ))}
      </Table>
      {editing && (
        <FollowUpForm
          followUp={editing}
          onClose={() => setEditing(null)}
          onSaved={() => {
            setEditing(null);
            done();
          }}
        />
      )}
    </>
  );
}

const KINDS: [string, string][] = [
  ["", "Everything"],
  ["call", "Calls"],
  ["follow_up", "Follow-ups"],
  ["lead_status", "Lead status"],
  ["product_interest", "Product interest"],
  ["note", "Notes"],
  ["interaction", "Contact with a person"],
];

/** Everything that happened with a customer (or one lead), newest first. */
export function Timeline({ customerId, leadId, version = 0 }: { customerId: string; leadId?: string; version?: number }) {
  const { nameOf } = useSession();
  const filters = useFilters({ kind: "" });
  const list = useLoad(JSON.stringify([filters.params, version]), () => {
    const { kind, offset, limit } = filters.params;
    return get<Page<Activity>>(`crm/customers/${customerId}/timeline`, { kind, offset, limit, lead_id: leadId });
  });
  return (
    <Card title="Activity">
      <div className="mb-4">
        <Select filters={filters} name="kind" label="Show" options={KINDS} />
      </div>
      <Listing list={list} filters={filters} empty="Nothing has happened yet.">
        {(items) => (
          <ol className="space-y-4">
            {items.map((a) => (
              <li key={a.id} className="text-sm">
                <p className="text-xs text-slate-500">
                  {when(a.occurred_at)} · {words(a.kind)} · {a.actor_id ? nameOf(a.actor_id) : "Automatic"}
                </p>
                <p className="whitespace-pre-wrap break-words text-slate-900">{a.text}</p>
                {typeof a.data.summary === "string" && <p className="text-slate-600">{a.data.summary}</p>}
                {a.kind === "follow_up" && typeof a.data.due_at === "string" && <p className="text-slate-600">Due {when(a.data.due_at)}</p>}
              </li>
            ))}
          </ol>
        )}
      </Listing>
    </Card>
  );
}
