"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { Icon } from "@/components/Icon";
import { useAction, useLoad } from "@/components/crm/hooks";
import { Empty, Loading, Pill, Problem, customerName, input, when, words } from "@/components/crm/ui";
import { get, post } from "@/lib/crmClient";
import type { Call, CallDetail, Lead, LeadDetail, Page, Playbook } from "@/types/crm";
import { ACTIVE_CALL_STATUSES } from "@/types/crm";

const POLL_MS = 2000;
// Laptop: leads and the call side by side, what we know below them. Wide screens: three columns.
const TALL = "xl:h-[calc(100vh-13rem)] xl:min-h-[34rem]";
const SIDE =
  "min-h-0 xl:col-span-2 2xl:col-span-1 2xl:flex 2xl:h-[calc(100vh-13rem)] 2xl:min-h-[34rem] 2xl:flex-col 2xl:overflow-y-auto";
const callButton =
  "inline-flex items-center justify-center gap-2 rounded-lg px-4 py-2 text-sm font-semibold text-white transition hover:brightness-110 disabled:opacity-50";
const greenButton = `${callButton} bg-emerald-600 shadow-[0_6px_20px_-6px_rgb(16_185_129/0.7)]`;
const redButton = `${callButton} bg-red-600 shadow-[0_6px_20px_-6px_rgb(239_68_68/0.7)]`;

function money(amount: string | null, currency: string | null): string {
  if (amount === null) return "Not known";
  const n = Number(amount);
  if (!currency) return n.toLocaleString();
  if (currency === "PKR" && n >= 100_000) {
    const lakh = n / 100_000;
    return n >= 10_000_000 ? `Rs ${(n / 10_000_000).toFixed(2)} crore` : `Rs ${lakh % 1 ? lakh.toFixed(1) : lakh} lakh`;
  }
  try {
    return new Intl.NumberFormat(undefined, { style: "currency", currency, maximumFractionDigits: 0 }).format(n);
  } catch {
    return `${n.toLocaleString()} ${currency}`;
  }
}

function clock(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds));
  return `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
}

const isActive = (call: Call | null) => !!call && ACTIVE_CALL_STATUSES.includes(call.status);

function scoreTone(score: number): string {
  if (score >= 70) return "from-emerald-500 to-emerald-400 text-emerald-700";
  if (score >= 40) return "from-amber-500 to-amber-400 text-amber-700";
  return "from-slate-500 to-slate-400 text-slate-700";
}

// --- left: the leads to call --------------------------------------------------------------------

function LeadList({ leads, selected, onSelect }: { leads: Lead[]; selected: string | null; onSelect: (id: string) => void }) {
  const [q, setQ] = useState("");
  const shown = useMemo(() => {
    const needle = q.trim().toLowerCase();
    return leads.filter(
      (l) =>
        !needle ||
        [l.customer.full_name, l.customer.company, l.customer.phone_number, l.product_name]
          .filter(Boolean)
          .some((v) => v!.toLowerCase().includes(needle)),
    );
  }, [leads, q]);

  return (
    <aside className={`panel flex max-h-[45vh] min-h-0 flex-col overflow-hidden xl:max-h-none ${TALL}`}>
      <div className="border-b border-slate-200/80 p-4">
        <p className="text-[11px] font-semibold uppercase tracking-wider text-slate-500">Leads to call · {leads.length}</p>
        <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search name, company, product" className={`${input} mt-3`} />
      </div>
      <ul className="min-h-0 flex-1 space-y-2 overflow-y-auto p-3">
        {shown.map((l) => {
          const active = l.id === selected;
          const tone = scoreTone(l.score);
          return (
            <li key={l.id}>
              <button
                type="button"
                onClick={() => onSelect(l.id)}
                className={`w-full rounded-xl border p-3 text-left transition ${
                  active
                    ? "border-brand-500/60 bg-brand-600/10 shadow-[0_0_0_1px_rgb(108_92_246/0.25)]"
                    : "border-slate-200 bg-slate-50/50 hover:border-slate-300 hover:bg-slate-100/60"
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="truncate text-sm font-semibold text-slate-900">{customerName(l.customer)}</span>
                  <span className={`rounded-full bg-gradient-to-r px-2 py-0.5 text-xs font-bold text-white ${tone.split(" ").slice(0, 2).join(" ")}`}>
                    {l.score}
                  </span>
                </div>
                <p className="mt-1 truncate text-xs text-slate-500">
                  {[l.customer.company, l.product_name, l.budget_amount ? `Budget ${money(l.budget_amount, l.budget_currency)}` : null]
                    .filter(Boolean)
                    .join(" · ") || l.customer.phone_number || "No details yet"}
                </p>
                <div className="mt-2 flex items-center gap-2">
                  <Pill value={l.status} />
                  {l.wants_person && <span className="text-[11px] font-medium text-amber-700">Wants a person</span>}
                </div>
              </button>
            </li>
          );
        })}
        {!shown.length && <li className="p-4 text-center text-sm text-slate-500">No lead matches.</li>}
      </ul>
    </aside>
  );
}

// --- centre: the call and what is said --------------------------------------------------------------

function Transcript({ call }: { call: CallDetail | null }) {
  const end = useRef<HTMLDivElement>(null);
  const count = call?.transcript.length ?? 0;
  useEffect(() => {
    end.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [count]);

  if (!call) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-3 text-center">
        <span className="flex h-12 w-12 items-center justify-center rounded-2xl bg-brand-600/15 text-brand-300 ring-1 ring-inset ring-brand-500/25">
          <Icon name="waveform" className="h-5 w-5" />
        </span>
        <p className="text-sm font-medium text-slate-800">No call with this lead yet</p>
        <p className="max-w-xs text-xs text-slate-500">Start a call and what the agent and the customer say appears here as they speak.</p>
      </div>
    );
  }
  return (
    <div className="space-y-3">
      {!count && (
        <p className="py-8 text-center text-sm text-slate-500">
          {isActive(call) ? "Waiting for the customer to answer…" : "Nothing was said in this call."}
        </p>
      )}
      {call.transcript.map((line, i) => {
        const agent = line.role === "agent";
        return (
          <div key={i} className={`flex gap-2.5 ${agent ? "" : "flex-row-reverse"}`}>
            <span
              className={`mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-full text-[10px] font-bold ${
                agent ? "bg-brand-600/20 text-brand-300" : "bg-violet-50 text-violet-700"
              }`}
            >
              {agent ? <Icon name="bot" className="h-3.5 w-3.5" /> : <Icon name="users" className="h-3.5 w-3.5" />}
            </span>
            <div className={`max-w-[80%] ${agent ? "" : "text-right"}`}>
              <p className="mb-1 text-[11px] font-medium text-slate-500">
                {agent ? "Agent" : "Customer"} · {new Date(line.at).toLocaleTimeString(undefined, { timeStyle: "short" })}
              </p>
              <p
                className={`inline-block rounded-2xl px-3.5 py-2 text-left text-sm leading-relaxed ${
                  agent ? "rounded-tl-sm bg-slate-100 text-slate-900" : "rounded-tr-sm bg-violet-50/70 text-slate-900"
                }`}
              >
                {line.text}
              </p>
            </div>
          </div>
        );
      })}
      <div ref={end} />
    </div>
  );
}

function StartCall({ lead, onStarted }: { lead: Lead; onStarted: (call: Call) => void }) {
  const [agreed, setAgreed] = useState(false);
  const [source, setSource] = useState("The customer asked us to call");
  const [purpose, setPurpose] = useState("");
  const { busy, error, act } = useAction();

  useEffect(() => {
    setAgreed(false);
    setPurpose(lead.product_name ? `To tell them about the ${lead.product_name} they asked about` : "");
  }, [lead.id, lead.product_name]);

  const start = () =>
    act(async () => {
      const call = await post<Call>("crm/calls", {
        lead_id: lead.id,
        consent_source: source.trim(),
        consent_obtained_at: new Date().toISOString(),
        purpose: purpose.trim() || null,
      });
      onStarted(call);
    });

  return (
    <div className="space-y-3 border-t border-slate-200/80 pt-4">
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="block">
          <span className="text-xs font-medium text-slate-600">Why we call (the agent may say this)</span>
          <input value={purpose} onChange={(e) => setPurpose(e.target.value)} className={`${input} mt-1`} maxLength={500} />
        </label>
        <label className="block">
          <span className="text-xs font-medium text-slate-600">How they agreed to be called</span>
          <input value={source} onChange={(e) => setSource(e.target.value)} className={`${input} mt-1`} maxLength={300} />
        </label>
      </div>
      <label className="flex items-start gap-2 text-sm text-slate-700">
        <input type="checkbox" checked={agreed} onChange={(e) => setAgreed(e.target.checked)} className="mt-0.5 accent-brand-600" />
        <span>This customer agreed to receive this call.</span>
      </label>
      {error && <Problem message={error} />}
      <button type="button" disabled={!agreed || source.trim().length < 3 || busy || !lead.customer.phone_number} onClick={() => void start()} className={greenButton}>
        <Icon name="phone" className="h-4 w-4" />
        {busy ? "Calling…" : `Call ${lead.customer.phone_number ?? "(no number)"}`}
      </button>
    </div>
  );
}

function CallPanel({ lead, call, onStarted, onHangUp, hanging, hangError }: {
  lead: Lead; call: CallDetail | null; onStarted: (call: Call) => void; onHangUp: () => void; hanging: boolean; hangError: string;
}) {
  const live = isActive(call);
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!live) return;
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, [live]);
  const seconds = !call ? 0 : live ? (now - new Date(call.started_at).getTime()) / 1000 : (call.duration_s ?? 0);

  return (
    <section className={`panel flex min-h-0 flex-col overflow-hidden ${TALL}`}>
      <div className="flex flex-wrap items-start justify-between gap-4 border-b border-slate-200/80 p-5">
        <div className="min-w-0">
          <h2 className="truncate text-xl font-bold text-slate-950">{customerName(lead.customer)}</h2>
          <p className="mt-1 truncate text-sm text-slate-500">
            {[lead.customer.company, lead.customer.phone_number === customerName(lead.customer) ? null : lead.customer.phone_number, lead.product_name]
              .filter(Boolean)
              .join(" · ")}
          </p>
        </div>
        <div className="text-right">
          <div className={`font-mono text-3xl font-bold tabular-nums ${live ? "text-emerald-700" : "text-slate-500"}`}>{clock(seconds)}</div>
          {call && (
            <div className="mt-1 flex items-center justify-end gap-2 text-xs">
              {live && <span className="h-2 w-2 animate-pulse rounded-full bg-emerald-400" aria-hidden="true" />}
              <Pill value={call.status} />
            </div>
          )}
        </div>
      </div>

      <div className="max-h-[60vh] min-h-48 flex-1 overflow-y-auto p-5 xl:max-h-none xl:min-h-0">
        <Transcript call={call} />
      </div>

      <div className="border-t border-slate-200/80 p-5">
        {live ? (
          <div className="flex flex-wrap items-center gap-3">
            <button type="button" onClick={onHangUp} disabled={hanging} className={redButton}>
              <Icon name="close" className="h-4 w-4" />
              {hanging ? "Ending…" : "End call"}
            </button>
            <span className="text-xs text-slate-500">The AI agent is talking with the customer. The conversation updates every 2 seconds.</span>
            {hangError && <Problem message={hangError} />}
          </div>
        ) : (
          <>
            {call && (
              <p className="mb-3 line-clamp-2 text-xs text-slate-500" title={call.summary ?? undefined}>
                Last call {when(call.started_at)}
                {call.outcome ? ` · ${words(call.outcome)}` : ""}
                {call.summary ? ` · ${call.summary}` : ""}
              </p>
            )}
            <StartCall lead={lead} onStarted={onStarted} />
          </>
        )}
      </div>
    </section>
  );
}

// --- right: what we know and how to answer -----------------------------------------------------------

function Side({ lead, playbook }: { lead: LeadDetail | null; playbook: Playbook | null }) {
  if (!lead) return <aside className={`panel p-5 ${SIDE}`}><Loading /></aside>;
  const heard = new Set(lead.objections.map((o) => o.type));
  const tone = scoreTone(lead.score);
  const rows: [string, React.ReactNode][] = [
    ["Company", lead.customer.company ?? "Not known"],
    ["Product", lead.product_name ?? "Not chosen"],
    ["Budget", money(lead.budget_amount, lead.budget_currency)],
    ["Timeline", lead.timeline ? words(lead.timeline) : "Not known"],
    ["Stage", <Pill key="s" value={lead.status} />],
  ];

  return (
    <aside className={`grid content-start gap-4 sm:grid-cols-2 ${SIDE}`}>
      <div className="panel p-4">
        <h3 className="text-[11px] font-semibold uppercase tracking-wider text-slate-500">Lead</h3>
        <dl className="mt-3 space-y-2 text-sm">
          {rows.map(([k, v]) => (
            <div key={k} className="flex items-center justify-between gap-3">
              <dt className="text-slate-500">{k}</dt>
              <dd className="truncate text-right font-medium text-slate-900">{v}</dd>
            </div>
          ))}
        </dl>
      </div>

      <div className="panel p-4">
        <div className="flex items-center justify-between">
          <h3 className="text-[11px] font-semibold uppercase tracking-wider text-slate-500">Lead score</h3>
          <span className={`text-sm font-bold ${tone.split(" ")[2]}`}>{lead.score} / 100</span>
        </div>
        <div className="mt-2 h-2 overflow-hidden rounded-full bg-slate-200">
          <div className={`h-full rounded-full bg-gradient-to-r transition-all ${tone.split(" ").slice(0, 2).join(" ")}`} style={{ width: `${lead.score}%` }} />
        </div>
        <p className="mt-2 text-xs text-slate-500">
          {lead.buying_intent ? `Buying intent: ${words(lead.buying_intent)}. ` : ""}Worked out from what the customer said, not a prediction.
        </p>
        {lead.summary && <p className="mt-3 border-t border-slate-200/80 pt-3 text-xs leading-relaxed text-slate-600">{lead.summary}</p>}
      </div>

      <div className="panel p-4">
        <h3 className="text-[11px] font-semibold uppercase tracking-wider text-slate-500">Objection answers</h3>
        {lead.objections.length > 0 && (
          <ul className="mt-3 space-y-2">
            {lead.objections.map((o) => (
              <li key={o.type} className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800">
                <span className="font-semibold">Heard: {words(o.type)}</span>
                {o.quote && <span className="mt-0.5 block italic opacity-80">&ldquo;{o.quote}&rdquo;</span>}
              </li>
            ))}
          </ul>
        )}
        <ul className="mt-3 space-y-2">
          {(playbook?.objections ?? []).map((o) => (
            <li
              key={o.objection}
              className={`rounded-lg border-l-2 px-3 py-2 text-xs leading-relaxed ${
                heard.has(o.objection) ? "border-amber-400 bg-amber-50/60 text-slate-800" : "border-slate-300 bg-slate-50/60 text-slate-600"
              }`}
            >
              <span className="font-semibold text-slate-800">&ldquo;{words(o.objection)}&rdquo;</span> → {o.reply}
            </li>
          ))}
        </ul>
      </div>

      <div className="panel p-4">
        <h3 className="text-[11px] font-semibold uppercase tracking-wider text-slate-500">Next step</h3>
        <p className="mt-3 rounded-lg border-l-2 border-emerald-400 bg-emerald-50/60 px-3 py-2 text-sm text-slate-800">
          {playbook?.next_step ?? "…"}
        </p>
      </div>
    </aside>
  );
}

// --- the page -------------------------------------------------------------------------------------

export function CallWorkspace() {
  const leads = useLoad("workspace-leads", () => get<Page<Lead>>("crm/leads", { limit: 100 }));
  const playbook = useLoad("workspace-playbook", () => get<Playbook>("crm/playbook"));
  const sorted = useMemo(() => [...(leads.data?.items ?? [])].sort((a, b) => b.score - a.score), [leads.data]);
  const [selected, setSelected] = useState<string | null>(null);
  const lead = sorted.find((l) => l.id === selected) ?? sorted[0] ?? null;
  const detail = useLoad(`workspace-lead-${lead?.id ?? ""}`, () =>
    lead ? get<LeadDetail>(`crm/leads/${lead.id}`) : Promise.resolve(null),
  );

  const [callId, setCallId] = useState<string | null>(null);
  const [call, setCall] = useState<CallDetail | null>(null);
  const hang = useAction();

  // The lead's latest call, whenever another lead is chosen.
  useEffect(() => {
    setCall(null);
    setCallId(null);
    if (!lead) return;
    let gone = false;
    get<Page<Call>>("crm/calls", { lead_id: lead.id, limit: 1 })
      .then((page) => !gone && setCallId(page.items[0]?.id ?? null))
      .catch(() => undefined);
    return () => {
      gone = true;
    };
  }, [lead?.id]);

  const refreshAfterCall = useCallback(() => {
    void detail.reload();
    void leads.reload();
  }, [detail, leads]);

  // Follow the call while it is going on.
  useEffect(() => {
    if (!callId) return;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let stopped = false;
    let wasLive = false;
    const tick = async () => {
      try {
        const next = await get<CallDetail>(`crm/calls/${callId}`);
        if (stopped) return;
        setCall(next);
        if (isActive(next)) {
          wasLive = true;
          timer = setTimeout(tick, POLL_MS);
        } else if (wasLive) {
          refreshAfterCall();
        }
      } catch {
        if (!stopped) timer = setTimeout(tick, POLL_MS * 2);
      }
    };
    void tick();
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [callId]);

  if (leads.loading && !leads.data) return <Loading />;
  if (leads.error) return <Problem message={leads.error} onRetry={leads.reload} />;
  if (!lead) return <Empty>No leads yet. Add a lead, or let a call or a chat create one.</Empty>;

  return (
    <div className="grid gap-4 xl:grid-cols-[17rem_minmax(0,1fr)] 2xl:grid-cols-[18rem_minmax(0,1fr)_20rem]">
      <LeadList leads={sorted} selected={lead.id} onSelect={setSelected} />
      <CallPanel
        lead={lead}
        call={call}
        onStarted={(c) => {
          setCall({ ...c, transcript: [] });
          setCallId(c.id);
        }}
        onHangUp={() => void hang.act(() => post(`crm/calls/${call!.id}/hangup`))}
        hanging={hang.busy}
        hangError={hang.error}
      />
      <Side lead={detail.data && detail.data.id === lead.id ? detail.data : null} playbook={playbook.data} />
    </div>
  );
}
