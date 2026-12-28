"use client";

import { useEffect, useState } from "react";

import { Card } from "@/components/Card";
import { PageHeader } from "@/components/PageHeader";
import { useAction, useLoad } from "@/components/crm/hooks";
import { Dialog, Empty, Field, Loading, Problem, button, input, plainButton, when } from "@/components/crm/ui";
import { get, post, put } from "@/lib/crmClient";
import type { Basis, DiscoverResult, Suggestion, Finding, Market, ProductOverview, Prospect, Report, ReportSummary } from "@/types/intelligence";

const COUNTRIES = [
  "Pakistan", "United Arab Emirates", "Saudi Arabia", "United Kingdom", "United States", "India",
  "Qatar", "Oman", "Bangladesh", "Canada", "Australia",
];
const SIZES = ["1-10", "11-50", "51-200", "201-1000", "1000+"];

const BASIS: Record<Basis, { label: string; tone: string }> = {
  seller: { label: "Seller / you", tone: "bg-brand-50 text-brand-700 ring-brand-200" },
  catalogue: { label: "Catalogue", tone: "bg-sky-50 text-sky-800 ring-sky-200" },
  ai_assumption: { label: "AI · unverified", tone: "bg-amber-50 text-amber-800 ring-amber-200" },
  rule_assumption: { label: "Rule · unverified", tone: "bg-violet-50 text-violet-800 ring-violet-200" },
  verified_external: { label: "Verified external source", tone: "bg-emerald-50 text-emerald-800 ring-emerald-200" },
};

function SourceTag({ p }: { p: Prospect }) {
  const v = p.verification ?? {};
  const tags: [string, string][] = [];
  tags.push(p.source === "openstreetmap" ? ["OpenStreetMap", "bg-sky-50 text-sky-800 ring-sky-200"] : ["Added by you", "bg-brand-50 text-brand-700 ring-brand-200"]);
  if (v.checked_at) tags.push(v.reachable ? ["Website verified", "bg-emerald-50 text-emerald-800 ring-emerald-200"] : ["Website not verified", "bg-amber-50 text-amber-800 ring-amber-200"]);
  return <>{tags.map(([t, tone]) => <span key={t} className={`rounded-full px-2 py-0.5 text-xs font-medium ring-1 ring-inset ${tone}`}>{t}</span>)}</>;
}

function DiscoverPanel({ report, onDone }: { report: Report; onDone: () => void }) {
  const industries = useLoad("industries", () => get<string[]>("intelligence/discovery/industries"));
  const [search, setSearch] = useState("");
  const [query, setQuery] = useState("");
  const suggestion = useLoad(`suggest:${report.product_id}:${query}`, () =>
    get<Suggestion>(`intelligence/discovery/suggest?${query ? `q=${encodeURIComponent(query)}` : `product_id=${report.product_id}`}`));
  const [city, setCity] = useState("");
  const [industry, setIndustry] = useState("");
  const [result, setResult] = useState<DiscoverResult | null>(null);
  const { busy, error, act } = useAction();
  const run = async () => {
    setResult(null);
    await act(async () => {
      const r = await post<DiscoverResult>(`intelligence/reports/${report.id}/discover`, { city, industry });
      setResult(r);
      onDone();
    });
  };
  return (
    <div className="mb-4 rounded-xl border border-slate-200 bg-white/60 p-4">
      <p className="text-sm font-medium text-slate-800">Find companies automatically</p>
      <p className="mt-1 text-xs text-slate-500">Searches OpenStreetMap (free, public business listings) in {report.country}. Only businesses, no private people. Everything found stays &quot;Not contacted&quot;.</p>
      <div className="mt-3 flex flex-wrap items-end gap-2">
        <Field label="What are you selling? (optional)">
          <input className={input} value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Laptop, CRM software, property…"
            onKeyDown={(e) => { if (e.key === "Enter") setQuery(search.trim()); }} />
        </Field>
        <button type="button" className={plainButton} onClick={() => setQuery(search.trim())}>Suggest buyers</button>
      </div>
      {suggestion.data && suggestion.data.industries.length > 0 && (
        <div className="mt-2 text-xs text-slate-600">
          <span>Businesses that may buy {query ? `“${query}”` : "this product"} ({suggestion.data.strategy_name}): </span>
          <span className="mt-1 inline-flex flex-wrap gap-1.5">
            {suggestion.data.industries.map((i) => (
              <button key={i} type="button" onClick={() => setIndustry(i)}
                className={`rounded-full px-2 py-0.5 ring-1 ring-inset ${industry === i ? "bg-brand-600 text-white ring-brand-600" : "bg-white text-slate-700 ring-slate-200 hover:ring-brand-300"}`}>
                {i}
              </button>
            ))}
          </span>
        </div>
      )}
      <div className="mt-3 flex flex-wrap items-end gap-3">
        <Field label="City"><input className={input} value={city} onChange={(e) => setCity(e.target.value)} placeholder="Lahore" /></Field>
        <Field label="Industry">
          <select className={input} value={industry} onChange={(e) => setIndustry(e.target.value)}>
            <option value="">Choose…</option>
            {(industries.data ?? []).map((i) => <option key={i} value={i}>{i}</option>)}
          </select>
        </Field>
        <button type="button" className={button} disabled={busy || city.trim().length < 2 || !industry} onClick={() => void run()}>
          {busy ? "Searching…" : "Find companies"}
        </button>
      </div>
      {error && <p className="mt-2 text-sm text-red-700" role="alert">{error}</p>}
      {result && (
        <p className="mt-2 text-sm text-slate-600" role="status">
          {result.found === 0 ? "No matching businesses are listed there yet. Try a bigger city or another industry." :
            `Found ${result.found}: ${result.added} added, ${result.skipped_duplicates} already in this report. Source: ${result.source}.`}
        </p>
      )}
    </div>
  );
}

const SECTIONS: [string, string][] = [
  ["industries", "Target industries"],
  ["company_types", "Company types"],
  ["company_sizes", "Company size (employees)"],
  ["locations", "Target locations"],
  ["departments", "Departments"],
  ["decision_makers", "Decision-makers"],
  ["customer_problems", "Customer problems"],
  ["benefits", "Product benefits"],
  ["competitors", "Competitors and alternatives"],
];

const lines = (text: string) => text.split("\n").map((l) => l.trim()).filter(Boolean);
const label = (s: string) => s.replaceAll("_", " ").replace(/^\w/, (c) => c.toUpperCase());

function BasisTag({ basis }: { basis: Basis }) {
  const b = BASIS[basis] ?? { label: basis, tone: "bg-slate-100 text-slate-700 ring-slate-200" };
  return <span className={`whitespace-nowrap rounded-full px-2 py-0.5 text-[11px] font-medium ring-1 ring-inset ${b.tone}`}>{b.label}</span>;
}

function Completeness({ value }: { value: number }) {
  const tone = value >= 70 ? "bg-brand-500" : value >= 40 ? "bg-amber-400" : "bg-red-400";
  return (
    <div className="flex items-center gap-2" title={`${value}% of the needed information is filled in`}>
      <div className="h-1.5 w-24 overflow-hidden rounded-full bg-slate-200">
        <div className={`h-full ${tone}`} style={{ width: `${value}%` }} />
      </div>
      <span className="text-xs text-slate-600">{value}% complete</span>
    </div>
  );
}

function ScoreBadge({ score, grade }: { score: number; grade: string }) {
  const tone = score >= 70 ? "bg-brand-50 text-brand-700 ring-brand-200" : score >= 40 ? "bg-amber-50 text-amber-800 ring-amber-200" : "bg-slate-100 text-slate-700 ring-slate-200";
  return (
    <span className={`inline-flex items-baseline gap-1 rounded-full px-2.5 py-0.5 text-sm font-semibold ring-1 ring-inset ${tone}`}>
      {score}
      <span className="text-[11px] font-normal">/100 · {grade}</span>
    </span>
  );
}

// --- the seller's market information -------------------------------------------------------

function MarketDialog({ product, onClose, onSaved }: { product: ProductOverview; onClose: () => void; onSaved: () => void }) {
  const m = product.market;
  const [form, setForm] = useState({
    target_market: m.target_market.join("\n"),
    problems_solved: m.problems_solved.join("\n"),
    competitors: m.competitors.join("\n"),
    unique_benefits: m.unique_benefits.join("\n"),
    packages: m.packages.map((p) => [p.name, p.price, p.description].join(" | ")).join("\n"),
  });
  const { act, busy, error } = useAction();
  const save = async () => {
    const body: Market = {
      target_market: lines(form.target_market),
      problems_solved: lines(form.problems_solved),
      competitors: lines(form.competitors),
      unique_benefits: lines(form.unique_benefits),
      packages: lines(form.packages).map((l) => {
        const [name, price = "", description = ""] = l.split("|").map((x) => x.trim());
        return { name, price, description };
      }),
    };
    if (await act(() => put(`intelligence/products/${product.id}/market`, body))) onSaved();
  };
  const area = (key: keyof typeof form, title: string, hint: string) => (
    <Field label={title} hint={hint}>
      <textarea className={`${input} min-h-[4.5rem]`} value={form[key]} onChange={(e) => setForm({ ...form, [key]: e.target.value })} />
    </Field>
  );
  return (
    <Dialog title={`Market information: ${product.name}`} onClose={onClose}>
      <div className="space-y-4">
        <p className="text-sm text-slate-600">What you know about the market. One item per line. It is only used for targeting, never in calls.</p>
        {area("target_market", "Target market", "For example: Car dealerships")}
        {area("problems_solved", "Problems it solves", "For example: Leads wait too long for a call")}
        {area("unique_benefits", "Unique benefits", "What makes it different")}
        {area("competitors", "Competitors", "Brands or alternatives buyers use today")}
        {area("packages", "Price packages", "name | price | description, one per line")}
        {error && <Problem message={error} />}
        <div className="flex justify-end gap-2">
          <button type="button" className={plainButton} onClick={onClose}>Cancel</button>
          <button type="button" className={button} disabled={busy} onClick={save}>{busy ? "Saving…" : "Save"}</button>
        </div>
      </div>
    </Dialog>
  );
}

// --- adding a prospect ---------------------------------------------------------------------

function ProspectDialog({ report, onClose, onSaved }: { report: Report; onClose: () => void; onSaved: () => void }) {
  const [f, setF] = useState({
    company_name: "", industry: "", country: report.country, city: "", company_size: "", website: "", description: "",
    contact_channel: "", contact_value: "", contact_source_url: "",
  });
  const [evidence, setEvidence] = useState([{ finding: "", source_url: "", observed_on: "" }]);
  const { act, busy, error } = useAction();
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement>) => setF({ ...f, [k]: e.target.value });
  const save = async () => {
    const body = {
      ...Object.fromEntries(Object.entries(f).map(([k, v]) => [k, v.trim() || null])),
      company_name: f.company_name.trim(),
      evidence: evidence
        .filter((e) => e.finding.trim())
        .map((e) => ({ finding: e.finding.trim(), source_url: e.source_url.trim() || null, observed_on: e.observed_on || null })),
    };
    if (await act(() => post(`intelligence/reports/${report.id}/prospects`, body))) onSaved();
  };
  return (
    <Dialog title="Add a company you found" onClose={onClose}>
      <div className="space-y-4">
        <p className="text-sm text-slate-600">
          Companies only, from public sources. Add the link for every finding: findings without a source are kept as unverified and earn no points.
          Nobody is contacted.
        </p>
        <Field label="Company name">
          <input className={input} value={f.company_name} onChange={set("company_name")} />
        </Field>
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Industry">
            <input className={input} list="report-industries" value={f.industry} onChange={set("industry")} />
            <datalist id="report-industries">
              {(report.content.profile.industries ?? []).map((i) => <option key={i.value} value={i.value} />)}
            </datalist>
          </Field>
          <Field label="Company size (employees)">
            <select className={input} value={f.company_size} onChange={set("company_size")}>
              <option value="">Unknown</option>
              {SIZES.map((s) => <option key={s}>{s}</option>)}
            </select>
          </Field>
          <Field label="Country"><input className={input} value={f.country} onChange={set("country")} /></Field>
          <Field label="City"><input className={input} value={f.city} onChange={set("city")} /></Field>
        </div>
        <Field label="Website"><input className={input} placeholder="https://" value={f.website} onChange={set("website")} /></Field>
        <Field label="What the company does">
          <textarea className={`${input} min-h-[4rem]`} value={f.description} onChange={set("description")} />
        </Field>
        <fieldset className="space-y-2">
          <legend className="mb-1 text-sm font-medium text-slate-700">Evidence of a possible need</legend>
          {evidence.map((e, i) => (
            <div key={i} className="grid gap-2 rounded-xl border border-slate-200 p-3 sm:grid-cols-[1fr_1fr_9rem]">
              <input className={`${input} sm:col-span-3`} placeholder="What you saw, e.g. hiring call agents to follow up leads" value={e.finding}
                onChange={(ev) => setEvidence(evidence.map((x, j) => (j === i ? { ...x, finding: ev.target.value } : x)))} />
              <input className={`${input} sm:col-span-2`} placeholder="Source link (https://…)" value={e.source_url}
                onChange={(ev) => setEvidence(evidence.map((x, j) => (j === i ? { ...x, source_url: ev.target.value } : x)))} />
              <input className={input} type="date" aria-label="Seen on" value={e.observed_on}
                onChange={(ev) => setEvidence(evidence.map((x, j) => (j === i ? { ...x, observed_on: ev.target.value } : x)))} />
            </div>
          ))}
          <button type="button" className="text-sm font-medium text-brand-700 hover:underline" onClick={() => setEvidence([...evidence, { finding: "", source_url: "", observed_on: "" }])}>
            + Add another finding
          </button>
        </fieldset>
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Published business contact" hint="Main line, general e-mail or contact form. Never a private person's details.">
            <select className={input} value={f.contact_channel} onChange={set("contact_channel")}>
              <option value="">None</option>
              <option value="business_phone">Business phone</option>
              <option value="business_email">Business e-mail</option>
              <option value="contact_form">Contact form</option>
            </select>
          </Field>
          <Field label="Contact"><input className={input} value={f.contact_value} onChange={set("contact_value")} disabled={!f.contact_channel} /></Field>
        </div>
        <Field label="Where the contact is published" hint="The page link: the company's own site scores highest.">
          <input className={input} placeholder="https://" value={f.contact_source_url} onChange={set("contact_source_url")} disabled={!f.contact_channel} />
        </Field>
        {error && <Problem message={error} />}
        <div className="flex justify-end gap-2">
          <button type="button" className={plainButton} onClick={onClose}>Cancel</button>
          <button type="button" className={button} disabled={busy || !f.company_name.trim()} onClick={save}>{busy ? "Scoring…" : "Score and save"}</button>
        </div>
      </div>
    </Dialog>
  );
}

// --- the report ----------------------------------------------------------------------------

function FindingList({ items }: { items: Finding[] }) {
  if (!items?.length) return <p className="text-sm text-slate-400">Nothing yet</p>;
  return (
    <ul className="space-y-2">
      {items.map((i) => (
        <li key={i.value} className="text-sm">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-medium text-slate-900">{i.value}</span>
            <BasisTag basis={i.basis} />
          </div>
          <p className="mt-0.5 text-xs leading-relaxed text-slate-500">{i.reason}</p>
        </li>
      ))}
    </ul>
  );
}

function ProspectRow({ p, reportId, onChanged }: { p: Prospect; reportId: string; onChanged: () => void }) {
  const [open, setOpen] = useState(false);
  const { busy, error, act } = useAction();
  const v = p.verification ?? {};
  return (
    <li className="rounded-xl border border-slate-200 bg-white/60">
      <button type="button" className="flex w-full flex-wrap items-center justify-between gap-3 px-4 py-3 text-left" onClick={() => setOpen(!open)} aria-expanded={open}>
        <span>
          <span className="font-medium text-slate-900">{p.company_name}</span>
          <span className="block text-xs text-slate-500">
            {[p.industry, p.city, p.country, p.company_size && `${p.company_size} employees`].filter(Boolean).join(" · ") || "No details"}
          </span>
        </span>
        <span className="flex items-center gap-2">
          <SourceTag p={p} />
          {p.do_not_call && <span className="rounded-full bg-red-50 px-2 py-0.5 text-xs font-medium text-red-700 ring-1 ring-inset ring-red-200">Do not call</span>}
          <span className="rounded-full bg-slate-100 px-2 py-0.5 text-xs text-slate-600">Not contacted</span>
          <ScoreBadge score={p.score} grade={p.grade} />
        </span>
      </button>
      {open && (
        <div className="space-y-4 border-t border-slate-200 px-4 py-3 text-sm">
          <table className="w-full text-left">
            <tbody>
              {Object.entries(p.breakdown).map(([k, f]) => (
                <tr key={k} className="align-top">
                  <td className="py-1 pr-3 font-medium text-slate-700">{label(k)}</td>
                  <td className="whitespace-nowrap py-1 pr-3 tabular-nums text-slate-900">{f.points}/{f.max}</td>
                  <td className="py-1 text-slate-600">{f.reason}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <div>
            <p className="mb-1 font-medium text-slate-700">Evidence</p>
            {p.evidence.length === 0 && <p className="text-slate-400">None</p>}
            <ul className="space-y-1">
              {p.evidence.map((e, i) => (
                <li key={i} className="text-slate-600">
                  {e.finding}{" "}
                  {e.source_url ? (
                    <a href={e.source_url} target="_blank" rel="noopener noreferrer nofollow" className="text-brand-700 hover:underline">source</a>
                  ) : (
                    <span className="text-amber-700">(no source: unverified)</span>
                  )}
                  {e.observed_on && <span className="text-slate-400"> · {e.observed_on}</span>}
                </li>
              ))}
            </ul>
          </div>
          <div className="flex flex-wrap items-center gap-3">
            {p.website ? (
              <button type="button" className={plainButton} disabled={busy}
                onClick={() => void act(() => post(`intelligence/reports/${reportId}/prospects/${p.id}/verify`, {})).then((ok) => ok && onChanged())}>
                {busy ? "Checking…" : v.checked_at ? "Check website again" : "Check website"}
              </button>
            ) : <span className="text-slate-400">No website to check</span>}
            {v.checked_at && (
              <span className="text-slate-600">
                {v.reachable ? `Reachable${v.title ? `: “${v.title}”` : ""}` : `Not verified${v.error ? `: ${v.error}` : ""}`}
                <span className="text-slate-400"> · {new Date(v.checked_at).toLocaleString()}</span>
              </span>
            )}
            {error && <span className="text-red-700" role="alert">{error}</span>}
          </div>
          {p.contact_value && (
            <p className="text-slate-600">
              Contact ({label(p.contact_channel ?? "")}): {p.contact_value}
              {p.contact_source_url && <> · <a href={p.contact_source_url} target="_blank" rel="noopener noreferrer nofollow" className="text-brand-700 hover:underline">published here</a></>}
            </p>
          )}
        </div>
      )}
    </li>
  );
}

function ReportView({ id }: { id: string }) {
  const report = useLoad(id, () => get<Report>(`intelligence/reports/${id}`));
  const [adding, setAdding] = useState(false);
  if (report.loading && !report.data) return <Card><Loading /></Card>;
  if (report.error) return <Problem message={report.error} onRetry={report.reload} />;
  const r = report.data;
  if (!r) return null;
  const c = r.content;
  const s = c.strategy;
  return (
    <div className="space-y-6">
      <Card>
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <h2 className="font-display text-2xl font-bold text-slate-950">{r.product_name}</h2>
            <p className="mt-1 text-sm text-slate-600">
              {r.country}
              {r.industries.length > 0 && <> · focus: {r.industries.join(", ")}</>} · {r.generator === "ai" ? `local AI (${r.model})` : "built-in rules"} · {when(r.created_at)}
            </p>
          </div>
          <div className="flex gap-2">
            <a className={plainButton} href={`/api/intelligence/reports/${r.id}/export?format=markdown`} download>Export Markdown</a>
            <a className={plainButton} href={`/api/intelligence/reports/${r.id}/export?format=json`} download>Export JSON</a>
          </div>
        </div>
        <div className="mt-4 flex flex-wrap items-center gap-2 text-xs text-slate-600">
          <span>Where each finding comes from:</span>
          {(Object.keys(BASIS) as Basis[]).map((b) => <BasisTag key={b} basis={b} />)}
          <span className="ml-auto">{c.unverified_findings} unverified suggestion(s) to check</span>
        </div>
        {r.warnings.length > 0 && (
          <ul className="mt-4 space-y-1 rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900">
            {r.warnings.map((w) => <li key={w}>{w}</li>)}
          </ul>
        )}
      </Card>

      <Card title="Product summary (from the catalogue)">
        <dl className="grid gap-3 text-sm sm:grid-cols-2">
          {c.product.description && <div className="sm:col-span-2"><dt className="font-medium text-slate-700">Description</dt><dd className="text-slate-600">{c.product.description}</dd></div>}
          {c.product.features.length > 0 && <div className="sm:col-span-2"><dt className="font-medium text-slate-700">Features</dt><dd className="text-slate-600">{c.product.features.join(" · ")}</dd></div>}
          <div><dt className="font-medium text-slate-700">Price</dt><dd className="text-slate-600">{c.product.price ?? "Not set"}</dd></div>
          <div><dt className="font-medium text-slate-700">Packages</dt><dd className="text-slate-600">{c.product.packages.map((p) => `${p.name} ${p.price}`.trim()).join(", ") || "None"}</dd></div>
        </dl>
        {c.product.missing.length > 0 && (
          <p className="mt-3 text-sm text-amber-800">Missing: {c.product.missing.map((m) => label(m.field)).join(", ")}</p>
        )}
      </Card>

      <Card title="Ideal customer profile">
        {c.fit_summary && (
          <p className="mb-5 text-sm leading-relaxed text-slate-700">
            {c.fit_summary.value} <BasisTag basis={c.fit_summary.basis} />
          </p>
        )}
        <div className="grid gap-6 md:grid-cols-2 xl:grid-cols-3">
          {SECTIONS.map(([key, title]) => (
            <div key={key}>
              <h3 className="mb-2 font-mono text-[11px] font-medium uppercase tracking-[0.14em] text-slate-500">{title}</h3>
              <FindingList items={c.profile[key] ?? []} />
            </div>
          ))}
        </div>
      </Card>

      <Card title="Research strategy">
        <div className="grid gap-6 md:grid-cols-2">
          <div>
            <h3 className="mb-2 text-sm font-semibold text-slate-800">Search keywords</h3>
            <div className="flex flex-wrap gap-1.5">
              {s.keywords.map((k) => <span key={k} className="rounded-full bg-slate-100 px-2.5 py-0.5 text-xs text-slate-700">{k}</span>)}
            </div>
            <h3 className="mb-2 mt-5 text-sm font-semibold text-slate-800">Example searches</h3>
            <ul className="list-inside list-disc space-y-0.5 text-sm text-slate-600">{s.example_searches.map((x) => <li key={x}>{x}</li>)}</ul>
            <h3 className="mb-2 mt-5 text-sm font-semibold text-slate-800">Evidence of a possible need</h3>
            <ul className="list-inside list-disc space-y-0.5 text-sm text-slate-600">{s.evidence_of_need.map((x) => <li key={x}>{x}</li>)}</ul>
          </div>
          <div>
            <h3 className="mb-2 text-sm font-semibold text-slate-800">Authorised public sources</h3>
            <ul className="space-y-2 text-sm">
              {s.sources.map((x) => (
                <li key={x.name}>
                  <span className="font-medium text-slate-800">{x.name}</span>
                  <span className="block text-slate-600">{x.use}</span>
                  <span className="block text-xs text-slate-500">{x.rules}</span>
                </li>
              ))}
            </ul>
          </div>
          <div>
            <h3 className="mb-2 text-sm font-semibold text-slate-800">Collect</h3>
            <ul className="list-inside list-disc space-y-0.5 text-sm text-slate-600">{s.information_to_collect.map((x) => <li key={x}>{x}</li>)}</ul>
          </div>
          <div>
            <h3 className="mb-2 text-sm font-semibold text-red-800">Never collect</h3>
            <ul className="list-inside list-disc space-y-0.5 text-sm text-slate-600">{s.never_collect.map((x) => <li key={x}>{x}</li>)}</ul>
            <h3 className="mb-2 mt-5 text-sm font-semibold text-slate-800">Compliance</h3>
            <ul className="list-inside list-disc space-y-0.5 text-sm text-slate-600">{s.compliance.map((x) => <li key={x}>{x}</li>)}</ul>
          </div>
        </div>
      </Card>

      <Card title="Scoring criteria (0–100)">
        <table className="w-full text-left text-sm">
          <tbody>
            {c.scoring_criteria.map((x) => (
              <tr key={x.factor} className="align-top">
                <td className="py-1.5 pr-3 font-medium text-slate-800">{label(x.factor)}</td>
                <td className="py-1.5 pr-3 tabular-nums text-slate-900">{x.max}</td>
                <td className="py-1.5 text-slate-600">{x.how}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>

      <Card title={`Prospects and fit scores (${r.prospects.length})`}>
        <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
          <p className="text-sm text-slate-600">Companies you found in public sources, scored against this profile. Nobody is called or e-mailed.</p>
          <button type="button" className={button} onClick={() => setAdding(true)}>Add company</button>
        </div>
        <DiscoverPanel report={r} onDone={() => void report.reload()} />
        {r.prospects.length === 0 ? <Empty>No companies yet. Find some automatically above, or add one you know.</Empty> : (
          <ul className="space-y-2">{r.prospects.map((p) => <ProspectRow key={p.id} p={p} reportId={r.id} onChanged={() => void report.reload()} />)}</ul>
        )}
      </Card>
      {adding && <ProspectDialog report={r} onClose={() => setAdding(false)} onSaved={() => { setAdding(false); void report.reload(); }} />}
    </div>
  );
}

// --- the page ------------------------------------------------------------------------------

export function TargetingPage() {
  const products = useLoad("products", () => get<ProductOverview[]>("intelligence/products"));
  const [productId, setProductId] = useState("");
  const [country, setCountry] = useState("Pakistan");
  const [industries, setIndustries] = useState("");
  const [useAi, setUseAi] = useState(true);
  const [editing, setEditing] = useState(false);
  const [reportId, setReportId] = useState("");
  const { act, busy, error } = useAction();

  const list = products.data ?? [];
  const product = list.find((p) => p.id === productId);
  useEffect(() => {
    if (!productId && list.length) setProductId(list[0].id);
  }, [productId, list]);
  const reports = useLoad(`reports-${productId}-${reportId}`, () =>
    productId ? get<{ items: ReportSummary[]; total: number }>("intelligence/reports", { product_id: productId, limit: 10 }) : Promise.resolve({ items: [], total: 0 }),
  );

  const generate = () =>
    act(async () => {
      const r = await post<Report>("intelligence/reports", {
        product_id: productId,
        country: country.trim(),
        industries: industries.split(",").map((x) => x.trim()).filter(Boolean),
        use_ai: useAi,
      });
      setReportId(r.id);
      void products.reload();
    });

  return (
    <>
      <PageHeader
        title="Customer Targeting"
        description="Which kinds of companies could need each product, how to research them from public sources, and how well the companies you find fit. Suggestions are labelled until someone checks them; nobody is contacted."
      />
      <div className="grid gap-6 xl:grid-cols-[22rem_1fr]">
        <div className="space-y-6">
          <Card title="New analysis">
            {products.loading && !products.data ? <Loading /> : products.error ? <Problem message={products.error} onRetry={products.reload} /> : list.length === 0 ? (
              <Empty>No active products. Add one under Products first.</Empty>
            ) : (
              <div className="space-y-4">
                <Field label="Product">
                  <select className={input} value={productId} onChange={(e) => { setProductId(e.target.value); setReportId(""); }}>
                    {list.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
                  </select>
                </Field>
                {product && (
                  <div className="space-y-2 rounded-xl bg-slate-50 px-3 py-2.5">
                    <Completeness value={product.completeness} />
                    {product.missing.length > 0 && (
                      <p className="text-xs text-slate-600">Missing: {product.missing.map((m) => label(m.field)).join(", ")}</p>
                    )}
                    <button type="button" className="text-xs font-medium text-brand-700 hover:underline" onClick={() => setEditing(true)}>
                      Edit market information
                    </button>
                  </div>
                )}
                <Field label="Target country">
                  <input className={input} list="countries" value={country} onChange={(e) => setCountry(e.target.value)} />
                  <datalist id="countries">{COUNTRIES.map((c) => <option key={c} value={c} />)}</datalist>
                </Field>
                <Field label="Focus industries (optional)" hint="Comma-separated. Empty: the system suggests them.">
                  <input className={input} placeholder="Car dealerships, Real estate agencies" value={industries} onChange={(e) => setIndustries(e.target.value)} />
                </Field>
                <label className="flex items-center gap-2 text-sm text-slate-700">
                  <input type="checkbox" checked={useAi} onChange={(e) => setUseAi(e.target.checked)} />
                  Use the local AI model (otherwise built-in rules)
                </label>
                {error && <Problem message={error} />}
                <button type="button" className={`${button} w-full`} disabled={busy || !productId || country.trim().length < 2} onClick={generate}>
                  {busy ? (useAi ? "The local AI is writing… (up to a minute)" : "Working…") : "Generate report"}
                </button>
              </div>
            )}
          </Card>

          <Card title="Saved reports">
            {reports.loading && !reports.data ? <Loading /> : reports.error ? <Problem message={reports.error} onRetry={reports.reload} /> : !reports.data?.items.length ? (
              <Empty>No reports for this product yet.</Empty>
            ) : (
              <ul className="space-y-1">
                {reports.data.items.map((r) => (
                  <li key={r.id}>
                    <button
                      type="button"
                      onClick={() => setReportId(r.id)}
                      className={`w-full rounded-xl px-3 py-2 text-left text-sm transition ${r.id === reportId ? "bg-brand-50 ring-1 ring-inset ring-brand-200" : "hover:bg-slate-50"}`}
                    >
                      <span className="font-medium text-slate-900">{r.country}</span>
                      <span className="text-slate-500"> · {r.generator === "ai" ? "AI" : "rules"} · {r.prospects} prospect(s)</span>
                      <span className="block text-xs text-slate-500">{when(r.created_at)}{r.industries.length ? ` · ${r.industries.join(", ")}` : ""}</span>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </Card>
        </div>

        <div>
          {reportId ? <ReportView key={reportId} id={reportId} /> : (
            <Card>
              <Empty>Choose a product and a country, then generate a report, or open a saved one.</Empty>
            </Card>
          )}
        </div>
      </div>
      {editing && product && (
        <MarketDialog product={product} onClose={() => setEditing(false)} onSaved={() => { setEditing(false); void products.reload(); }} />
      )}
    </>
  );
}
