"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";

import { Card } from "@/components/Card";
import { PageHeader } from "@/components/PageHeader";
import { useSession } from "@/components/crm/SignedIn";
import { CustomerForm, FollowUpForm, LeadForm } from "@/components/crm/forms";
import { useAction, useLoad } from "@/components/crm/hooks";
import { CallTable, Facts, FollowUpTable, LeadTable, Listing, Search, Select, Table, Timeline, useFilters } from "@/components/crm/lists";
import { CustomerLink, Field, Loading, Pill, Problem, button, customerName, input, plainButton, when, words } from "@/components/crm/ui";
import { get, patch, post, put, remove } from "@/lib/crmClient";
import { LEAD_STATUSES, type Call, type Customer, type FollowUp, type Lead, type LeadDetail, type Page, type Role, type User } from "@/types/crm";

const cell = "py-2.5 pr-4 align-top";

function Toolbar({ children }: { children: React.ReactNode }) {
  return <div className="mb-4 flex flex-col gap-2 sm:flex-row sm:flex-wrap">{children}</div>;
}

/** "Everyone", "Mine", "Nobody", and for admins each colleague. */
function useOwnerOptions(): [string, string][] {
  const { user, colleagues, isAdmin } = useSession();
  const others = isAdmin ? colleagues.filter((c) => c.id !== user.id).map((c): [string, string] => [c.id, c.full_name]) : [];
  return [["", "Assigned to anyone"], [user.id, "Assigned to me"], ["nobody", "Not assigned"], ...others];
}

/** The API takes "unassigned" separately from a person's id. */
function owner({ assigned_to, ...params }: Record<string, string | number>) {
  return assigned_to === "nobody" ? { ...params, unassigned: true } : { ...params, assigned_to };
}

export function CustomersPage() {
  const router = useRouter();
  const { nameOf } = useSession();
  const filters = useFilters({ assigned_to: "", inactive_days: "", sort: "recent" });
  const [adding, setAdding] = useState(false);
  const list = useLoad(JSON.stringify(filters.params), () => get<Page<Customer>>("crm/customers", owner(filters.params)));
  return (
    <>
      <PageHeader
        title="Customers"
        description="Everyone you have been in contact with. Callers are added automatically."
        actions={
          <button type="button" className={button} onClick={() => setAdding(true)}>
            Add customer
          </button>
        }
      />
      <Card>
        <Toolbar>
          <Search filters={filters} label="Search name, company, number, e-mail" />
          <Select filters={filters} name="assigned_to" label="Assigned to" options={useOwnerOptions()} />
          <Select
            filters={filters} name="inactive_days" label="Last contact"
            options={[["", "Any last contact"], ["30", "No contact for 30 days"], ["90", "No contact for 90 days"]]}
          />
          <Select filters={filters} name="sort" label="Sort by" options={[["recent", "Latest contact first"], ["name", "By name"], ["created", "Newest first"]]} />
        </Toolbar>
        <Listing list={list} filters={filters} empty="No customers yet. Add one, or wait for the first call.">
          {(items) => (
            <Table head={["Name", "Contact", "Source", "Assigned to", "Last contact"]}>
              {items.map((c) => (
                <tr key={c.id}>
                  <td className={cell}>
                    <CustomerLink customer={c} />
                    {c.company && <span className="block text-xs text-slate-500">{c.company}</span>}
                  </td>
                  <td className={cell}>
                    {c.phone_number && <span className="block whitespace-nowrap">{c.phone_number}</span>}
                    {c.email}
                    {c.do_not_call && <span className="block text-xs font-medium text-red-700">Do not call</span>}
                  </td>
                  <td className={cell}>{c.source}</td>
                  <td className={`${cell} whitespace-nowrap`}>{nameOf(c.assigned_to)}</td>
                  <td className={`${cell} whitespace-nowrap`}>{when(c.last_interaction_at)}</td>
                </tr>
              ))}
            </Table>
          )}
        </Listing>
      </Card>
      {adding && <CustomerForm customer={null} onClose={() => setAdding(false)} onSaved={(c) => router.push(`/customers/${c.id}`)} />}
    </>
  );
}

function NoteForm({ customerId, onSaved }: { customerId: string; onSaved: () => void }) {
  const { busy, error, act } = useAction();
  const [text, setText] = useState("");
  const [kind, setKind] = useState("note");
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (await act(() => post(`crm/customers/${customerId}/notes`, { text, kind }))) {
      setText("");
      onSaved();
    }
  };
  return (
    <Card title="Add to the activity">
      <form onSubmit={submit} className="space-y-3">
        <Field label="Text">
          <textarea required rows={3} maxLength={5000} value={text} onChange={(e) => setText(e.target.value)} className={input} />
        </Field>
        <Field label="This is">
          <select value={kind} onChange={(e) => setKind(e.target.value)} className={input}>
            <option value="note">A note</option>
            <option value="interaction">A contact I had with the customer</option>
          </select>
        </Field>
        {error && <Problem message={error} />}
        <button type="submit" disabled={busy || !text.trim()} className={button}>
          Add
        </button>
      </form>
    </Card>
  );
}

export function CustomerPage({ id }: { id: string }) {
  const router = useRouter();
  const { isAdmin, nameOf, refreshReminders } = useSession();
  const [version, setVersion] = useState(0);
  const [form, setForm] = useState<"edit" | "lead" | "followup" | null>(null);
  const erase = useAction();
  const customer = useLoad(`${id}/${version}`, () => get<Customer>(`crm/customers/${id}`));
  const leads = useLoad(`${id}/${version}`, () => get<Page<Lead>>("crm/leads", { customer_id: id, limit: 100 }));
  const calls = useLoad(`${id}/${version}`, () => get<Page<Call>>("crm/calls", { customer_id: id, limit: 10 }));
  const followUps = useLoad(`${id}/${version}`, () => get<Page<FollowUp>>("crm/followups", { customer_id: id, limit: 20 }));
  const changed = () => {
    setForm(null);
    setVersion((v) => v + 1);
    refreshReminders();
  };
  const c = customer.data;
  if (customer.error) return <Problem message={customer.error} onRetry={() => void customer.reload()} />;
  if (!c) return <Loading />;

  const onErase = async () => {
    const question = "Erase this customer with all leads, follow-ups, transcripts and recordings? This cannot be undone.";
    if (window.confirm(question) && (await erase.act(() => remove(`crm/customers/${id}`)))) router.push("/customers");
  };

  return (
    <>
      <PageHeader
        title={customerName(c)}
        description={c.full_name ? (c.company ?? undefined) : "The name is not known yet."}
        actions={
          <>
            <button type="button" className={plainButton} onClick={() => setForm("edit")}>
              Edit
            </button>
            <button type="button" className={plainButton} onClick={() => setForm("lead")}>
              Add lead
            </button>
            <button type="button" className={button} onClick={() => setForm("followup")}>
              Plan follow-up
            </button>
          </>
        }
      />
      <div className="grid gap-6 lg:grid-cols-3">
        <div className="min-w-0 space-y-6 lg:col-span-2">
          <Card title="Leads">
            <Listing list={leads} empty="No leads yet.">
              {(items) => <LeadTable leads={items} withCustomer={false} />}
            </Listing>
          </Card>
          <Card title="Follow-ups">
            <Listing list={followUps} empty="No follow-ups.">
              {(items) => <FollowUpTable items={items} withCustomer={false} onChanged={changed} />}
            </Listing>
          </Card>
          <Card title="Latest calls">
            <Listing list={calls} empty="No calls yet.">
              {(items) => <CallTable calls={items} withCustomer={false} />}
            </Listing>
          </Card>
          <Timeline customerId={id} version={version} />
        </div>
        <div className="min-w-0 space-y-6">
          <Card title="Details">
            <div className="space-y-4">
              {c.do_not_call && <p className="rounded-md bg-red-50 px-3 py-2 text-sm font-medium text-red-700">Do not call this customer.</p>}
              <Facts
                rows={[
                  ["Phone", c.phone_number ?? "Not known"],
                  ["E-mail", c.email ?? "Not known"],
                  ["Company", c.company ?? "Not known"],
                  ["Source", c.source ?? "Not known"],
                  ["Assigned to", nameOf(c.assigned_to)],
                  ["Last contact", when(c.last_interaction_at)],
                  ["Added", when(c.created_at)],
                  ["Notes", c.notes ?? "None"],
                ]}
              />
              <Link href={`/customers/${id}/activity`} className="block text-sm font-medium text-brand-600 hover:underline">
                Activity on its own page
              </Link>
              {isAdmin && (
                <button type="button" disabled={erase.busy} onClick={() => void onErase()} className="text-sm font-medium text-red-700 hover:underline">
                  Erase customer
                </button>
              )}
              {erase.error && <Problem message={erase.error} />}
            </div>
          </Card>
          <NoteForm customerId={id} onSaved={changed} />
        </div>
      </div>
      {form === "edit" && <CustomerForm customer={c} onClose={() => setForm(null)} onSaved={changed} />}
      {form === "lead" && <LeadForm lead={null} customer={c} onClose={() => setForm(null)} onSaved={changed} />}
      {form === "followup" && <FollowUpForm followUp={null} customer={c} onClose={() => setForm(null)} onSaved={changed} />}
    </>
  );
}

export function ActivityPage({ id }: { id: string }) {
  const customer = useLoad(id, () => get<Customer>(`crm/customers/${id}`));
  if (customer.error) return <Problem message={customer.error} onRetry={() => void customer.reload()} />;
  if (!customer.data) return <Loading />;
  return (
    <>
      <PageHeader
        title={`Activity of ${customerName(customer.data)}`}
        actions={
          <Link href={`/customers/${id}`} className={plainButton}>
            Back to the customer
          </Link>
        }
      />
      <Timeline customerId={id} />
    </>
  );
}

const STATUS_OPTIONS: [string, string][] = [["", "Any status"], ...LEAD_STATUSES.map((s): [string, string] => [s, words(s)])];

export function LeadsPage() {
  const router = useRouter();
  const filters = useFilters({ status: "", assigned_to: "", min_score: "" });
  const [adding, setAdding] = useState(false);
  const list = useLoad(JSON.stringify(filters.params), () => get<Page<Lead>>("crm/leads", owner(filters.params)));
  return (
    <>
      <PageHeader
        title="Leads"
        description="Possible sales, from first contact to the order. Calls move a lead forward; you can change it at any time."
        actions={
          <button type="button" className={button} onClick={() => setAdding(true)}>
            Add lead
          </button>
        }
      />
      <Card>
        <Toolbar>
          <Search filters={filters} label="Search customer or product" />
          <Select filters={filters} name="status" label="Status" options={STATUS_OPTIONS} />
          <Select filters={filters} name="assigned_to" label="Assigned to" options={useOwnerOptions()} />
          <Select filters={filters} name="min_score" label="Score" options={[["", "Any score"], ["35", "Score 35 or more"], ["60", "Score 60 or more"]]} />
        </Toolbar>
        <Listing list={list} filters={filters} empty="No leads yet. They appear after the first calls, or you add one.">
          {(items) => <LeadTable leads={items} />}
        </Listing>
      </Card>
      {adding && <LeadForm lead={null} onClose={() => setAdding(false)} onSaved={(lead) => router.push(`/leads/${lead.id}`)} />}
    </>
  );
}

function StatusForm({ lead, onSaved }: { lead: LeadDetail; onSaved: () => void }) {
  const { busy, error, act } = useAction();
  const [status, setStatus] = useState<string>(lead.status);
  const [order, setOrder] = useState("");
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    const body = { status, ...(status === "converted" && order.trim() ? { order_reference: order.trim() } : {}) };
    if (await act(() => put(`crm/leads/${lead.id}`, body))) {
      setOrder("");
      onSaved();
    }
  };
  return (
    <form onSubmit={submit} className="space-y-3">
      <Field label="Status">
        <select value={status} onChange={(e) => setStatus(e.target.value)} className={input}>
          {LEAD_STATUSES.map((s) => (
            <option key={s} value={s}>
              {words(s)}
            </option>
          ))}
        </select>
      </Field>
      {status === "converted" && (
        <Field label="Order or invoice number" hint="Only with a number it counts as a purchase in the figures.">
          <input value={order} maxLength={100} onChange={(e) => setOrder(e.target.value)} className={input} />
        </Field>
      )}
      {error && <Problem message={error} />}
      <button type="submit" disabled={busy || (status === lead.status && !order.trim())} className={button}>
        Change status
      </button>
    </form>
  );
}

export function LeadPage({ id }: { id: string }) {
  const { nameOf, refreshReminders } = useSession();
  const [version, setVersion] = useState(0);
  const [form, setForm] = useState<"edit" | "followup" | null>(null);
  const { data: lead, error, reload } = useLoad(`${id}/${version}`, () => get<LeadDetail>(`crm/leads/${id}`));
  const followUps = useLoad(`${id}/${version}`, () => get<Page<FollowUp>>("crm/followups", { lead_id: id, limit: 20 }));
  const changed = () => {
    setForm(null);
    setVersion((v) => v + 1);
    refreshReminders();
  };
  if (error) return <Problem message={error} onRetry={() => void reload()} />;
  if (!lead) return <Loading />;
  const wishes = lead.requirements.filter((r) => !r.replaced);
  return (
    <>
      <PageHeader
        title={lead.product_name ? `Lead: ${lead.product_name}` : "Lead"}
        description={customerName(lead.customer)}
        actions={
          <>
            <Link href={`/customers/${lead.customer.id}`} className={plainButton}>
              Open customer
            </Link>
            <button type="button" className={plainButton} onClick={() => setForm("edit")}>
              Edit
            </button>
            <button type="button" className={button} onClick={() => setForm("followup")}>
              Plan follow-up
            </button>
          </>
        }
      />
      <div className="grid gap-6 lg:grid-cols-3">
        <div className="min-w-0 space-y-6 lg:col-span-2">
          <Card title="What we know">
            <Facts
              rows={[
                ["Last call", lead.summary ?? "No call yet"],
                ["Requirements", wishes.length ? <List items={wishes.map((r) => (r.source === "call" ? `“${r.text}”` : r.text))} /> : "Not known"],
                ["Objections", lead.objections.length ? <List items={lead.objections.map((o) => `${words(o.type)}: “${o.quote}”`)} /> : "None"],
                ["Budget", lead.budget_amount ? `${Number(lead.budget_amount).toLocaleString()} ${lead.budget_currency ?? ""}` : "Not known"],
                ["Wants to buy", lead.timeline ?? "Not known"],
                ["Buying intent", lead.buying_intent ? words(lead.buying_intent) : "Not known"],
                ["Source", lead.source ?? "Not known"],
                ["Assigned to", nameOf(lead.assigned_to)],
                ["Last activity", when(lead.last_activity_at)],
                ["Orders", lead.orders.length ? lead.orders.join(", ") : "None"],
              ]}
            />
          </Card>
          <Card title="Follow-ups">
            <Listing list={followUps} empty="No follow-ups for this lead.">
              {(items) => <FollowUpTable items={items} withCustomer={false} onChanged={changed} />}
            </Listing>
          </Card>
          <Timeline customerId={lead.customer.id} leadId={id} version={version} />
        </div>
        <div className="min-w-0 space-y-6">
          <Card title={<span className="flex items-center gap-2">Status <Pill value={lead.status} /></span>}>
            {lead.wants_person && (
              <p className="mb-3 rounded-md bg-violet-50 px-3 py-2 text-sm font-medium text-violet-800">The customer asked for a person.</p>
            )}
            <StatusForm key={`${lead.status}/${version}`} lead={lead} onSaved={changed} />
          </Card>
          <Card title={`Score: ${lead.score} of 100`}>
            {lead.score_factors.length === 0 ? (
              <p className="text-sm text-slate-500">The score comes from calls. There has been none yet.</p>
            ) : (
              <ul className="space-y-3 text-sm">
                {lead.score_factors.map((f) => (
                  <li key={f.key}>
                    <span className="flex justify-between gap-2 font-medium">
                      {words(f.key)}
                      <span className="tabular-nums">
                        {f.points} / {f.max}
                      </span>
                    </span>
                    <span className="text-slate-600">{f.reason}</span>
                  </li>
                ))}
              </ul>
            )}
          </Card>
        </div>
      </div>
      {form === "edit" && <LeadForm lead={lead} onClose={() => setForm(null)} onSaved={changed} />}
      {form === "followup" && <FollowUpForm followUp={null} customer={lead.customer} leadId={id} onClose={() => setForm(null)} onSaved={changed} />}
    </>
  );
}

function List({ items }: { items: string[] }) {
  return (
    <ul className="list-disc space-y-1 pl-4">
      {items.map((text, i) => (
        <li key={i}>{text}</li>
      ))}
    </ul>
  );
}

export function CallHistoryPage() {
  const filters = useFilters({ direction: "", status: "", since: "" });
  const list = useLoad(JSON.stringify(filters.params), () => {
    const { since, ...params } = filters.params;
    return get<Page<Call>>("crm/calls", { ...params, since: since ? new Date(`${since}T00:00`).toISOString() : "" });
  });
  return (
    <>
      <PageHeader title="Call history" description="Every call with its outcome and summary. Open a call to read what was said." />
      <Card>
        <Toolbar>
          <Search filters={filters} label="Search customer" />
          <Select filters={filters} name="direction" label="Direction" options={[["", "Both directions"], ["inbound", "Incoming"], ["outbound", "Outgoing"]]} />
          <Select
            filters={filters} name="status" label="Status"
            options={[["", "Any status"], ...["completed", "no_answer", "busy", "rejected", "canceled", "failed", "in_progress"].map((s): [string, string] => [s, words(s)])]}
          />
          <input type="date" aria-label="From date" value={filters.value("since")} onChange={(e) => filters.set("since", e.target.value)} className={`${input} sm:w-auto`} />
        </Toolbar>
        <Listing list={list} filters={filters} empty="No calls yet.">
          {(items) => <CallTable calls={items} />}
        </Listing>
      </Card>
    </>
  );
}

export function FollowUpsPage() {
  const { refreshReminders } = useSession();
  const filters = useFilters({ show: "pending", assigned_to: "" });
  const [adding, setAdding] = useState(false);
  const owners = useOwnerOptions().filter(([value]) => value !== "nobody");
  const list = useLoad(JSON.stringify(filters.params), () => {
    const { show, ...params } = filters.params;
    return get<Page<FollowUp>>("crm/followups", { ...params, ...(show === "overdue" ? { overdue: true } : { status: show }) });
  });
  return (
    <>
      <PageHeader
        title="Follow-ups"
        description="What you promised to do, and when. These are tasks for people: the AI never calls because of a follow-up."
        actions={
          <button type="button" className={button} onClick={() => setAdding(true)}>
            Plan follow-up
          </button>
        }
      />
      <Card>
        <Toolbar>
          <Search filters={filters} label="Search customer or notes" />
          <Select
            filters={filters} name="show" label="Status"
            options={[["pending", "Open"], ["overdue", "Overdue"], ["completed", "Completed"], ["cancelled", "Cancelled"], ["", "All"]]}
          />
          <Select filters={filters} name="assigned_to" label="Assigned to" options={owners} />
        </Toolbar>
        <Listing list={list} filters={filters} empty="No open follow-ups.">
          {(items) => <FollowUpTable items={items} onChanged={() => void list.reload()} />}
        </Listing>
      </Card>
      {adding && (
        <FollowUpForm
          followUp={null}
          onClose={() => setAdding(false)}
          onSaved={() => {
            setAdding(false);
            void list.reload();
            refreshReminders();
          }}
        />
      )}
    </>
  );
}

const ROLES: Record<Role, string> = { owner: "Owner", admin: "Admin", member: "Sales representative" };

export function TeamPage() {
  const { user, isAdmin } = useSession();
  return (
    <>
      <PageHeader title="Settings" description="Your password and the people who use this system." />
      <div className="space-y-6">
        {isAdmin && <Team />}
        <PasswordForm key={user.id} />
      </div>
    </>
  );
}

function Team() {
  const { user } = useSession();
  const list = useLoad("users", () => get<User[]>("auth/users"));
  const { busy, error, act } = useAction();
  const roles = (user.role === "owner" ? ["member", "admin", "owner"] : ["member"]) as Role[];
  const submit = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const form = e.currentTarget;
    if (await act(() => post("auth/users", Object.fromEntries(new FormData(form))))) {
      form.reset();
      void list.reload();
    }
  };
  return (
    <Card title="Team">
      {list.error ? (
        <Problem message={list.error} onRetry={() => void list.reload()} />
      ) : !list.data ? (
        <Loading />
      ) : (
        <div className="overflow-x-auto">
          <Table head={["Name", "E-mail", "Role", "Last sign-in", "Access"]}>
            {list.data.map((u) => (
              <tr key={u.id}>
                <td className={cell}>{u.full_name}</td>
                <td className={cell}>{u.email}</td>
                <td className={cell}>{ROLES[u.role]}</td>
                <td className={`${cell} whitespace-nowrap`}>{when(u.last_login_at)}</td>
                <td className={cell}>
                  {u.id === user.id ? (
                    "You"
                  ) : (
                    <button
                      type="button" disabled={busy} className="font-medium text-brand-600 hover:underline disabled:opacity-50"
                      onClick={() => void act(() => patch(`auth/users/${u.id}`, { is_active: !u.is_active })).then((ok) => (ok ? list.reload() : undefined))}
                    >
                      {u.is_active ? "Deactivate" : "Activate"}
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </Table>
        </div>
      )}
      <form onSubmit={submit} className="mt-6 grid gap-4 border-t border-slate-200 pt-4 sm:grid-cols-2">
        <Field label="Name">
          <input name="full_name" required maxLength={200} className={input} />
        </Field>
        <Field label="E-mail address">
          <input name="email" type="email" required autoComplete="off" className={input} />
        </Field>
        <Field label="Role" hint="Sales representatives see unassigned customers and their own.">
          <select name="role" className={input}>
            {roles.map((r) => (
              <option key={r} value={r}>
                {ROLES[r]}
              </option>
            ))}
          </select>
        </Field>
        <Field label="First password" hint="At least 12 characters. The person can change it here.">
          <input name="password" type="password" required minLength={12} maxLength={200} autoComplete="new-password" className={input} />
        </Field>
        <div className="space-y-3 sm:col-span-2">
          {error && <Problem message={error} />}
          <button type="submit" disabled={busy} className={button}>
            Add person
          </button>
        </div>
      </form>
    </Card>
  );
}

function PasswordForm() {
  const { busy, error, act } = useAction();
  const [done, setDone] = useState(false);
  const submit = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const form = e.currentTarget;
    setDone(false);
    if (await act(() => post("auth/password", Object.fromEntries(new FormData(form))))) {
      form.reset();
      setDone(true);
    }
  };
  return (
    <Card title="Change your password">
      <form onSubmit={submit} className="max-w-sm space-y-4">
        <Field label="Current password">
          <input name="current_password" type="password" required autoComplete="current-password" className={input} />
        </Field>
        <Field label="New password" hint="At least 12 characters. Your other devices are signed out.">
          <input name="new_password" type="password" required minLength={12} maxLength={200} autoComplete="new-password" className={input} />
        </Field>
        {error && <Problem message={error} />}
        {done && <p role="status" className="text-sm text-emerald-800">The password was changed.</p>}
        <button type="submit" disabled={busy} className={button}>
          Change password
        </button>
      </form>
    </Card>
  );
}
