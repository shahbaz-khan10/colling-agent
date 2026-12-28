"use client";

import Link from "next/link";
import { useState } from "react";

import { Card } from "@/components/Card";
import { PageHeader } from "@/components/PageHeader";
import { useAction, useLoad } from "@/components/crm/hooks";
import { Dialog, Empty, Field, Loading, Problem, button, input, plainButton, when } from "@/components/crm/ui";
import { get, patch, post, remove } from "@/lib/crmClient";
import type { Campaign, CampaignStatus, CampaignSummary, Strategy } from "@/types/campaigns";
import type { Lead, Page } from "@/types/crm";
import type { ProductOverview } from "@/types/intelligence";

const STATUS: Record<CampaignStatus, { label: string; tone: string }> = {
  draft: { label: "Draft", tone: "bg-slate-100 text-slate-700 ring-slate-200" },
  active: { label: "Active", tone: "bg-emerald-50 text-emerald-800 ring-emerald-200" },
  paused: { label: "Paused", tone: "bg-amber-50 text-amber-800 ring-amber-200" },
  completed: { label: "Completed", tone: "bg-sky-50 text-sky-800 ring-sky-200" },
};

function StatusTag({ status }: { status: CampaignStatus }) {
  const s = STATUS[status];
  return <span className={`rounded-full px-2 py-0.5 text-xs font-medium ring-1 ring-inset ${s.tone}`}>{s.label}</span>;
}

// --- create / edit ---------------------------------------------------------------------------

function CampaignDialog({ campaign, onClose, onSaved }: { campaign?: CampaignSummary; onClose: () => void; onSaved: (id: string) => void }) {
  const products = useLoad("products", () => get<ProductOverview[]>("intelligence/products"));
  const strategies = useLoad("strategies", () => get<Strategy[]>("campaigns/strategies"));
  const [f, setF] = useState({
    name: campaign?.name ?? "",
    product_id: campaign?.product_id ?? "",
    strategy_id: campaign && !campaign.strategy_auto ? campaign.strategy.id : "",
    audience: campaign?.audience ?? "",
    purpose: campaign?.purpose ?? "",
  });
  const { busy, error, act } = useAction();
  const set = (k: keyof typeof f, v: string) => setF((x) => ({ ...x, [k]: v }));
  const save = () =>
    act(async () => {
      const body = { ...f, product_id: f.product_id || null, strategy_id: f.strategy_id || null };
      const saved = campaign
        ? await patch<CampaignSummary>(`campaigns/${campaign.id}`, body)
        : await post<CampaignSummary>("campaigns", body);
      onSaved(saved.id);
    });
  return (
    <Dialog title={campaign ? "Edit campaign" : "New campaign"} onClose={onClose}>
      <div className="grid gap-4">
        <Field label="Name"><input className={input} value={f.name} onChange={(e) => set("name", e.target.value)} placeholder="Back to university laptops" /></Field>
        <Field label="Product" hint="John uses this product's details, offers and FAQs.">
          <select className={input} value={f.product_id} onChange={(e) => set("product_id", e.target.value)}>
            <option value="">No single product</option>
            {(products.data ?? []).map((p) => <option key={p.id} value={p.id}>{p.name}{p.category ? ` (${p.category})` : ""}</option>)}
          </select>
        </Field>
        <Field label="Sales strategy" hint="Automatic picks it from the product's category.">
          <select className={input} value={f.strategy_id} onChange={(e) => set("strategy_id", e.target.value)}>
            <option value="">Automatic</option>
            {(strategies.data ?? []).map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
          </select>
        </Field>
        <Field label="Target audience" hint="Who these calls are for; John adapts to them.">
          <textarea className={input} rows={2} value={f.audience} onChange={(e) => set("audience", e.target.value)} placeholder="University students in Lahore" />
        </Field>
        <Field label="Reason for the call" hint="Said plainly if the customer asks why we are calling. Empty: from the product.">
          <input className={input} value={f.purpose} onChange={(e) => set("purpose", e.target.value)} maxLength={500} />
        </Field>
        {error && <p className="text-sm text-red-700" role="alert">{error}</p>}
        <div className="flex justify-end gap-2">
          <button type="button" className={plainButton} onClick={onClose}>Cancel</button>
          <button type="button" className={button} disabled={busy || f.name.trim().length < 2} onClick={() => void save()}>
            {busy ? "Saving…" : "Save"}
          </button>
        </div>
      </div>
    </Dialog>
  );
}

function AddLeadsDialog({ campaign, onClose, onSaved }: { campaign: Campaign; onClose: () => void; onSaved: () => void }) {
  const leads = useLoad("all-leads", () => get<Page<Lead>>("crm/leads", { limit: 100 }));
  const have = new Set(campaign.lead_list.map((l) => l.id));
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [q, setQ] = useState("");
  const { busy, error, act } = useAction();
  const needle = q.trim().toLowerCase();
  const shown = (leads.data?.items ?? []).filter((l) => !have.has(l.id)).filter((l) =>
    !needle || [l.customer?.full_name, l.customer?.phone_number, l.product_name].some((v) => (v ?? "").toLowerCase().includes(needle)));
  const toggle = (id: string) => setPicked((s) => { const n = new Set(s); if (n.has(id)) n.delete(id); else n.add(id); return n; });
  return (
    <Dialog title="Add leads" onClose={onClose}>
      <input className={input} value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search name, number or product" />
      <div className="mt-3 max-h-80 overflow-y-auto rounded-xl border border-slate-200">
        {leads.loading && !leads.data ? <Loading /> : shown.length === 0 ? <Empty>No more leads to add.</Empty> : (
          <ul className="divide-y divide-slate-100">
            {shown.map((l) => (
              <li key={l.id}>
                <label className="flex cursor-pointer items-center gap-3 px-3 py-2 text-sm">
                  <input type="checkbox" checked={picked.has(l.id)} onChange={() => toggle(l.id)} />
                  <span className="flex-1">
                    <span className="font-medium text-slate-900">{l.customer?.full_name ?? l.customer?.phone_number ?? "Unknown"}</span>
                    <span className="block text-xs text-slate-500">{[l.customer?.phone_number, l.product_name, l.status].filter(Boolean).join(" · ")}</span>
                  </span>
                  <span className="tabular-nums text-xs text-slate-500">{l.score}</span>
                </label>
              </li>
            ))}
          </ul>
        )}
      </div>
      {error && <p className="mt-2 text-sm text-red-700" role="alert">{error}</p>}
      <div className="mt-4 flex justify-end gap-2">
        <button type="button" className={plainButton} onClick={onClose}>Cancel</button>
        <button type="button" className={button} disabled={busy || picked.size === 0}
          onClick={() => void act(() => post(`campaigns/${campaign.id}/leads`, { lead_ids: [...picked] })).then((ok) => ok && onSaved())}>
          {busy ? "Adding…" : `Add ${picked.size || ""}`.trim()}
        </button>
      </div>
    </Dialog>
  );
}

// --- one campaign ----------------------------------------------------------------------------

function StrategyCard({ s, auto }: { s: Strategy; auto: boolean }) {
  return (
    <Card title={`How John sells: ${s.name}${auto ? " (automatic)" : ""}`}>
      <div className="grid gap-5 text-sm md:grid-cols-2">
        <div>
          <h3 className="mb-2 font-mono text-[11px] font-medium uppercase tracking-[0.14em] text-slate-500">What he finds out</h3>
          <ol className="list-decimal space-y-1 pl-5 text-slate-700">{s.learn.map((x) => <li key={x}>{x}</li>)}</ol>
          <p className="mt-2 text-xs text-slate-500">One at a time, only when it helps, never what the customer already said.</p>
        </div>
        <div className="space-y-4">
          <div>
            <h3 className="mb-1 font-mono text-[11px] font-medium uppercase tracking-[0.14em] text-slate-500">Next step</h3>
            <p className="text-slate-700">{s.visit ? `A ${s.visit}, or a call back from ${s.team}.` : `A call back from ${s.team}.`}</p>
          </div>
          {s.pitch.length > 0 && (
            <div>
              <h3 className="mb-1 font-mono text-[11px] font-medium uppercase tracking-[0.14em] text-slate-500">Pitch</h3>
              <ul className="list-disc space-y-1 pl-5 text-slate-700">{s.pitch.map((x) => <li key={x}>{x}</li>)}</ul>
            </div>
          )}
          {Object.keys(s.objections).length > 0 && (
            <div>
              <h3 className="mb-1 font-mono text-[11px] font-medium uppercase tracking-[0.14em] text-slate-500">Typical concerns</h3>
              <ul className="space-y-1 text-slate-700">{Object.entries(s.objections).map(([k, v]) => <li key={k}><span className="font-medium">{k}:</span> {v}</li>)}</ul>
            </div>
          )}
        </div>
      </div>
    </Card>
  );
}

function CampaignView({ id, onChanged, onDeleted }: { id: string; onChanged: () => void; onDeleted: () => void }) {
  const c = useLoad(id, () => get<Campaign>(`campaigns/${id}`));
  const [editing, setEditing] = useState(false);
  const [adding, setAdding] = useState(false);
  const { busy, error, act } = useAction();
  if (c.loading && !c.data) return <Card><Loading /></Card>;
  if (c.error) return <Problem message={c.error} onRetry={c.reload} />;
  const k = c.data;
  if (!k) return null;
  const refresh = () => { void c.reload(); onChanged(); };
  const setStatus = (status: CampaignStatus) => void act(() => patch(`campaigns/${k.id}`, { status })).then((ok) => ok && refresh());
  return (
    <div className="space-y-6">
      <Card>
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <div className="flex items-center gap-2">
              <h2 className="font-display text-2xl font-bold text-slate-950">{k.name}</h2>
              <StatusTag status={k.status} />
            </div>
            <p className="mt-1 text-sm text-slate-600">{k.product_name ?? "No single product"} · {k.leads} lead(s) · {k.callable} callable · {k.calls} call(s)</p>
          </div>
          <div className="flex flex-wrap gap-2">
            {k.status !== "active" && <button type="button" className={button} disabled={busy} onClick={() => setStatus("active")}>Activate</button>}
            {k.status === "active" && <button type="button" className={plainButton} disabled={busy} onClick={() => setStatus("paused")}>Pause</button>}
            {k.status !== "completed" && <button type="button" className={plainButton} disabled={busy} onClick={() => setStatus("completed")}>Mark completed</button>}
            <button type="button" className={plainButton} onClick={() => setEditing(true)}>Edit</button>
            <button type="button" className={plainButton} disabled={busy}
              onClick={() => { if (confirm("Delete this campaign? Its leads, customers and calls stay.")) void act(() => remove(`campaigns/${k.id}`)).then((ok) => ok && onDeleted()); }}>
              Delete
            </button>
          </div>
        </div>
        {error && <p className="mt-2 text-sm text-red-700" role="alert">{error}</p>}
        <dl className="mt-4 grid gap-3 text-sm sm:grid-cols-2">
          <div><dt className="font-medium text-slate-700">Target audience</dt><dd className="text-slate-600">{k.audience ?? "Not set"}</dd></div>
          <div><dt className="font-medium text-slate-700">Reason for the call</dt><dd className="text-slate-600">{k.purpose ?? "Not set"}</dd></div>
        </dl>
      </Card>

      <StrategyCard s={k.strategy} auto={k.strategy_auto} />

      <Card title={`Leads (${k.lead_list.length})`}>
        <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
          <p className="text-sm text-slate-600">Nobody is called automatically. Start each call yourself; numbers on the Do Not Call list or that opted out are never called.</p>
          <button type="button" className={button} onClick={() => setAdding(true)}>Add leads</button>
        </div>
        {k.lead_list.length === 0 ? <Empty>No leads yet. Add some from your CRM.</Empty> : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="text-xs text-slate-500">
                <tr><th className="py-2 pr-3 font-medium">Lead</th><th className="py-2 pr-3 font-medium">Status</th><th className="py-2 pr-3 font-medium">Score</th><th className="py-2 pr-3 font-medium">Last call</th><th className="py-2" /></tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {k.lead_list.map((l) => (
                  <tr key={l.id} className="align-middle">
                    <td className="py-2 pr-3"><span className="font-medium text-slate-900">{l.name ?? l.phone_number ?? "Unknown"}</span><span className="block text-xs text-slate-500">{l.phone_number}</span></td>
                    <td className="py-2 pr-3 text-slate-600">{l.status.replaceAll("_", " ")}</td>
                    <td className="py-2 pr-3 tabular-nums text-slate-700">{l.score}</td>
                    <td className="py-2 pr-3 text-slate-600">{l.last_call_status ? `${l.last_call_status.replaceAll("_", " ")} · ${when(l.last_call_at)}` : "Never"}</td>
                    <td className="py-2 text-right">
                      <span className="inline-flex items-center gap-2">
                        {l.do_not_call ? (
                          <span className="rounded-full bg-red-50 px-2 py-0.5 text-xs font-medium text-red-700 ring-1 ring-inset ring-red-200">Do not call</span>
                        ) : k.status === "active" ? (
                          <Link className={plainButton} href={`/live-calls?campaign=${k.id}&lead=${l.id}`}>Call</Link>
                        ) : (
                          <span className="text-xs text-slate-400">Activate to call</span>
                        )}
                        <button type="button" className="text-xs text-slate-500 hover:text-red-700" aria-label="Remove from campaign"
                          onClick={() => void act(() => remove(`campaigns/${k.id}/leads/${l.id}`)).then((ok) => ok && refresh())}>Remove</button>
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
      {editing && <CampaignDialog campaign={k} onClose={() => setEditing(false)} onSaved={() => { setEditing(false); refresh(); }} />}
      {adding && <AddLeadsDialog campaign={k} onClose={() => setAdding(false)} onSaved={() => { setAdding(false); refresh(); }} />}
    </div>
  );
}

// --- the page --------------------------------------------------------------------------------

export function CampaignsPage() {
  const [version, setVersion] = useState(0);
  const list = useLoad(`campaigns:${version}`, () => get<CampaignSummary[]>("campaigns"));
  const [selected, setSelected] = useState("");
  const [creating, setCreating] = useState(false);
  const items = list.data ?? [];
  const current = selected || items[0]?.id || "";
  return (
    <>
      <PageHeader
        title="Campaigns"
        description="One product, one audience and one sales strategy. The same John adapts his questions, pitch and next step to each campaign. Calls are always started by a person."
      />
      <div className="grid gap-6 xl:grid-cols-[22rem_1fr]">
        <Card title="Your campaigns">
          <button type="button" className={`${button} mb-4 w-full`} onClick={() => setCreating(true)}>New campaign</button>
          {list.loading && !list.data ? <Loading /> : list.error ? <Problem message={list.error} onRetry={list.reload} /> : items.length === 0 ? (
            <Empty>No campaigns yet. Create one for a product, then add leads.</Empty>
          ) : (
            <ul className="space-y-2">
              {items.map((c) => (
                <li key={c.id}>
                  <button type="button" onClick={() => setSelected(c.id)}
                    className={`w-full rounded-xl border px-3 py-2 text-left text-sm transition ${c.id === current ? "border-brand-300 bg-brand-50" : "border-slate-200 bg-white/60 hover:border-brand-200"}`}>
                    <span className="flex items-center justify-between gap-2"><span className="font-medium text-slate-900">{c.name}</span><StatusTag status={c.status} /></span>
                    <span className="block text-xs text-slate-500">{c.product_name ?? "No single product"} · {c.strategy.name} · {c.leads} lead(s)</span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </Card>
        {current ? (
          <CampaignView key={current} id={current} onChanged={() => setVersion((v) => v + 1)}
            onDeleted={() => { setSelected(""); setVersion((v) => v + 1); }} />
        ) : (
          <Card><Empty>Create a campaign to start.</Empty></Card>
        )}
      </div>
      {creating && <CampaignDialog onClose={() => setCreating(false)} onSaved={(id) => { setCreating(false); setSelected(id); setVersion((v) => v + 1); }} />}
    </>
  );
}
