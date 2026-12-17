"use client";

import Link from "next/link";
import { useState } from "react";

import { useSession } from "@/components/crm/SignedIn";
import { useAction, useDelayed, useLoad } from "@/components/crm/hooks";
import { Dialog, Field, Problem, button, customerName, input, plainButton, toLocalInput, words } from "@/components/crm/ui";
import { CrmError, get, post, put } from "@/lib/crmClient";
import { FOLLOW_UP_KINDS, type Customer, type CustomerRef, type FollowUp, type Lead, type LeadDetail, type Page } from "@/types/crm";

const orNull = (value: string) => value.trim() || null;

function Buttons({ busy, onCancel, label = "Save" }: { busy: boolean; onCancel: () => void; label?: string }) {
  return (
    <div className="flex justify-end gap-2">
      <button type="button" onClick={onCancel} className={plainButton}>
        Cancel
      </button>
      <button type="submit" disabled={busy} className={button}>
        {busy ? "Saving…" : label}
      </button>
    </div>
  );
}

/** Admins assign work to anyone; others take it or give it back. */
export function Assignee({ value, onChange }: { value: string | null; onChange: (id: string | null) => void }) {
  const { user, colleagues, isAdmin, nameOf } = useSession();
  const choices = isAdmin ? colleagues : colleagues.filter((c) => c.id === user.id || c.id === value);
  return (
    <select
      value={value ?? ""} onChange={(e) => onChange(e.target.value || null)} className={input}
      disabled={!isAdmin && value !== null && value !== user.id}
    >
      <option value="">Nobody</option>
      {choices.map((c) => (
        <option key={c.id} value={c.id}>
          {c.id === user.id ? `${c.full_name} (you)` : c.full_name}
        </option>
      ))}
      {value && !choices.some((c) => c.id === value) && <option value={value}>{nameOf(value)}</option>}
    </select>
  );
}

export function CustomerForm({ customer, onClose, onSaved }: { customer: Customer | null; onClose: () => void; onSaved: (c: Customer) => void }) {
  const { busy, error, act } = useAction();
  const [duplicate, setDuplicate] = useState<string | null>(null);
  const [assigned, setAssigned] = useState(customer?.assigned_to ?? null);

  const submit = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const form = new FormData(e.currentTarget);
    const text = (name: string) => orNull(String(form.get(name) ?? ""));
    const body = {
      full_name: text("full_name"), phone_number: text("phone_number"), email: text("email"), company: text("company"),
      source: text("source"), notes: text("notes"), assigned_to: assigned,
    };
    setDuplicate(null);
    await act(async () => {
      try {
        onSaved(customer ? await put<Customer>(`crm/customers/${customer.id}`, body) : await post<Customer>("crm/customers", body));
      } catch (err) {
        const id = err instanceof CrmError && (err.details as { customer_id?: string } | undefined)?.customer_id;
        if (id) setDuplicate(id);
        throw err;
      }
    });
  };

  return (
    <Dialog title={customer ? "Edit customer" : "Add customer"} onClose={onClose}>
      <form onSubmit={submit} className="space-y-4">
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Full name">
            <input name="full_name" maxLength={200} defaultValue={customer?.full_name ?? ""} className={input} />
          </Field>
          <Field label="Company">
            <input name="company" maxLength={200} defaultValue={customer?.company ?? ""} className={input} />
          </Field>
          <Field label="Phone number">
            <input name="phone_number" type="tel" maxLength={30} defaultValue={customer?.phone_number ?? ""} placeholder="+923001234567" className={input} />
          </Field>
          <Field label="E-mail address">
            <input name="email" type="email" maxLength={320} defaultValue={customer?.email ?? ""} className={input} />
          </Field>
          <Field label="Source">
            <input name="source" maxLength={100} defaultValue={customer?.source ?? ""} placeholder="Website, referral…" className={input} />
          </Field>
          <Field label="Assigned to">
            <Assignee value={assigned} onChange={setAssigned} />
          </Field>
        </div>
        <Field label="Notes">
          <textarea name="notes" rows={3} maxLength={5000} defaultValue={customer?.notes ?? ""} className={input} />
        </Field>
        {error && <Problem message={error} />}
        {duplicate && (
          <Link href={`/customers/${duplicate}`} onClick={onClose} className="block text-sm font-medium text-brand-600 hover:underline">
            Open the existing customer
          </Link>
        )}
        <Buttons busy={busy} onCancel={onClose} />
      </form>
    </Dialog>
  );
}

/** Search for a customer by name, company, number or e-mail address. */
export function CustomerPicker({ onPick }: { onPick: (customer: Customer) => void }) {
  const [q, setQ] = useState("");
  const query = useDelayed(q);
  const { data, error } = useLoad(query, () => get<Page<Customer>>("crm/customers", { q: query, limit: 8 }));
  return (
    <div>
      <Field label="Find a customer">
        <input type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Name, company, number or e-mail" className={input} />
      </Field>
      {error && <Problem message={error} />}
      <ul className="mt-2 divide-y divide-slate-100 rounded-md border border-slate-200">
        {data?.items.map((c) => (
          <li key={c.id}>
            <button type="button" onClick={() => onPick(c)} className="w-full px-3 py-2 text-left text-sm hover:bg-slate-50">
              {customerName(c)} <span className="text-slate-500">{c.full_name ? (c.company ?? c.phone_number ?? c.email) : ""}</span>
            </button>
          </li>
        ))}
        {data?.items.length === 0 && <li className="px-3 py-2 text-sm text-slate-500">No customer found.</li>}
      </ul>
    </div>
  );
}

export function LeadForm({ lead, customer, onClose, onSaved }: {
  lead: Lead | null; customer?: CustomerRef; onClose: () => void; onSaved: (lead: LeadDetail) => void;
}) {
  const { busy, error, act } = useAction();
  const [who, setWho] = useState<CustomerRef | null>(lead?.customer ?? customer ?? null);
  const [assigned, setAssigned] = useState(lead?.assigned_to ?? null);
  const products = useLoad("products", () => get<{ items: { id: string; name: string }[] }>("products", { limit: 200 }));
  const [product, setProduct] = useState(lead?.product_id ?? "");
  const own = lead?.requirements.filter((r) => r.source === "user").map((r) => r.text).join("\n") ?? "";

  const submit = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const form = new FormData(e.currentTarget);
    const text = (name: string) => orNull(String(form.get(name) ?? ""));
    const budget = text("budget");
    const body = {
      source: text("source"), product_id: product || null, timeline: text("timeline"), assigned_to: assigned,
      budget_amount: budget, budget_currency: budget ? (text("currency")?.toUpperCase() ?? null) : null,
      requirements: String(form.get("requirements") ?? "").split("\n").map((l) => l.trim()).filter(Boolean),
    };
    await act(async () =>
      onSaved(
        lead ? await put<LeadDetail>(`crm/leads/${lead.id}`, body) : await post<LeadDetail>("crm/leads", { ...body, customer_id: who?.id }),
      ),
    );
  };

  return (
    <Dialog title={lead ? "Edit lead" : "Add lead"} onClose={onClose}>
      {!who ? (
        <CustomerPicker onPick={setWho} />
      ) : (
        <form onSubmit={submit} className="space-y-4">
          <p className="text-sm text-slate-600">Customer: {customerName(who)}</p>
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Interested in">
              <select value={product} onChange={(e) => setProduct(e.target.value)} className={input}>
                <option value="">{lead?.product_name && !lead.product_id ? lead.product_name : "Not known"}</option>
                {products.data?.items.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
                {lead?.product_id && !products.data?.items.some((p) => p.id === lead.product_id) && (
                  <option value={lead.product_id}>{lead.product_name}</option>
                )}
              </select>
            </Field>
            <Field label="Assigned to">
              <Assignee value={assigned} onChange={setAssigned} />
            </Field>
            <Field label="Budget">
              <span className="flex gap-2">
                <input name="budget" type="number" min={0} step="0.01" defaultValue={lead?.budget_amount ?? ""} className={input} />
                <input
                  name="currency" aria-label="Currency" maxLength={3} pattern="[A-Za-z]{3}" title="Three letters, for example PKR"
                  defaultValue={lead?.budget_currency ?? ""} placeholder="PKR" className={`${input} w-20`}
                />
              </span>
            </Field>
            <Field label="Wants to buy">
              <input name="timeline" maxLength={200} defaultValue={lead?.timeline ?? ""} placeholder="Next month" className={input} />
            </Field>
            <Field label="Source">
              <input name="source" maxLength={100} defaultValue={lead?.source ?? ""} className={input} />
            </Field>
          </div>
          <Field label="Requirements" hint="One per line. What the customer said on calls is kept separately.">
            <textarea name="requirements" rows={3} defaultValue={own} className={input} />
          </Field>
          {error && <Problem message={error} />}
          <Buttons busy={busy} onCancel={onClose} />
        </form>
      )}
    </Dialog>
  );
}

export function FollowUpForm({ followUp, customer, leadId, onClose, onSaved }: {
  followUp: FollowUp | null; customer?: CustomerRef; leadId?: string; onClose: () => void; onSaved: (f: FollowUp) => void;
}) {
  const { user } = useSession();
  const { busy, error, act } = useAction();
  const [who, setWho] = useState<CustomerRef | null>(followUp?.customer ?? customer ?? null);
  const [assigned, setAssigned] = useState<string | null>(followUp ? followUp.assigned_to : user.id);
  const [due, setDue] = useState(() => toLocalInput(followUp?.due_at ?? new Date(Date.now() + 24 * 3600_000)));

  const submit = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const form = new FormData(e.currentTarget);
    const body = {
      kind: form.get("kind"), notes: orNull(String(form.get("notes") ?? "")), assigned_to: assigned,
      // An unchanged time is left out, so an overdue follow-up can still be edited.
      ...(followUp && due === toLocalInput(followUp.due_at) ? {} : { due_at: new Date(due).toISOString() }),
    };
    await act(async () =>
      onSaved(
        followUp
          ? await put<FollowUp>(`crm/followups/${followUp.id}`, body)
          : await post<FollowUp>("crm/followups", { ...body, customer_id: who?.id, lead_id: leadId ?? null }),
      ),
    );
  };

  return (
    <Dialog title={followUp ? "Edit follow-up" : "Plan follow-up"} onClose={onClose}>
      {!who ? (
        <CustomerPicker onPick={setWho} />
      ) : (
        <form onSubmit={submit} className="space-y-4">
          <p className="text-sm text-slate-600">Customer: {customerName(who)}. This is a reminder for a person; nobody is called automatically.</p>
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Date and time">
              <input type="datetime-local" required value={due} onChange={(e) => setDue(e.target.value)} className={input} />
            </Field>
            <Field label="How">
              <select name="kind" defaultValue={followUp?.kind ?? "call"} className={input}>
                {FOLLOW_UP_KINDS.map((k) => (
                  <option key={k} value={k}>
                    {words(k)}
                  </option>
                ))}
              </select>
            </Field>
            <Field label="Assigned to">
              <Assignee value={assigned} onChange={setAssigned} />
            </Field>
          </div>
          <Field label="Notes">
            <textarea name="notes" rows={3} maxLength={5000} defaultValue={followUp?.notes ?? ""} className={input} />
          </Field>
          {error && <Problem message={error} />}
          <Buttons busy={busy} onCancel={onClose} />
        </form>
      )}
    </Dialog>
  );
}
