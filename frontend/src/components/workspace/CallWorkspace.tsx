"use client";

import Link from "next/link";
import { useEffect, useMemo, useRef, useState } from "react";

import { useSystemStatus } from "@/components/StatusProvider";
import { useSession } from "@/components/crm/SignedIn";
import { useAction, useLoad } from "@/components/crm/hooks";
import { customerName } from "@/components/crm/ui";
import { get, post } from "@/lib/crmClient";
import type { Campaign } from "@/types/campaigns";
import type { Call, CallDetail, Lead, LeadDetail, Page, Playbook } from "@/types/crm";
import { ACTIVE_CALL_STATUSES } from "@/types/crm";

import { LogoMark } from "@/components/Logo";
import { ThemeToggle } from "@/components/ThemeToggle";

import s from "./workspace.module.css";

const POLL_MS = 2000;

const NAV = [
  { label: "Call Workspace", href: "/live-calls" },
  { label: "Leads", href: "/leads" },
  { label: "Call History", href: "/call-history" },
  { label: "Dashboard", href: "/" },
  { label: "Settings", href: "/settings" },
];

const STAGE: Record<string, string> = {
  new: "New",
  contacted: "Contacted",
  interested: "Interested",
  qualified: "Qualified",
  follow_up: "Follow-up",
  converted: "Converted",
  lost: "Lost",
};

const OBJECTION: Record<string, string> = {
  too_expensive: "Too expensive",
  needs_time: "Need time to think",
  not_interested: "Not interested",
  uses_competitor: "Already have one",
  must_consult: "Must ask family first",
  no_trust: "Don't trust it",
  wants_discount: "Wants a discount",
};

const CALL_STATE: Record<string, string> = {
  queued: "Starting call",
  dialing: "Dialling",
  ringing: "Ringing",
  in_progress: "In call",
  on_hold: "On hold",
  transferring: "Transferring",
  transferred: "Transferred",
  completed: "Completed",
  busy: "Busy",
  rejected: "Rejected",
  no_answer: "No answer",
  canceled: "Cancelled",
  failed: "Failed",
};

function money(amount: string | null, currency: string | null): string | null {
  if (amount === null) return null;
  const n = Number(amount);
  if ((currency === "PKR" || currency === "INR") && n >= 100_000) {
    const sign = currency === "PKR" ? "Rs " : "₹";
    return n >= 10_000_000 ? `${sign}${+(n / 10_000_000).toFixed(2)}Cr` : `${sign}${+(n / 100_000).toFixed(1)}L`;
  }
  try {
    return new Intl.NumberFormat("en", { style: "currency", currency: currency ?? "USD", maximumFractionDigits: 0 }).format(n);
  } catch {
    return n.toLocaleString("en");
  }
}

function clock(seconds: number): string {
  const v = Math.max(0, Math.floor(seconds));
  return `${String(Math.floor(v / 60)).padStart(2, "0")}:${String(v % 60).padStart(2, "0")}`;
}

const isActive = (call: Call | null) => !!call && ACTIVE_CALL_STATUSES.includes(call.status);

function leadLine(l: Lead): string {
  const budget = money(l.budget_amount, l.budget_currency);
  return [l.customer.company, l.product_name, budget ? `Budget ${budget}` : null].filter(Boolean).join(" · ") || (l.customer.phone_number ?? "");
}

export function CallWorkspace() {
  const { report } = useSystemStatus();
  const { user, signOut } = useSession();
  const online = report?.backend.status === "ok";

  // --- leads ---
  const leads = useLoad("workspace-leads", () => get<Page<Lead>>("crm/leads", { limit: 100 }));
  const playbook = useLoad("workspace-playbook", () => get<Playbook>("crm/playbook"));
  const sorted = useMemo(() => [...(leads.data?.items ?? [])].sort((a, b) => b.score - a.score), [leads.data]);
  const [q, setQ] = useState("");
  const needle = q.trim().toLowerCase();
  const shown = sorted.filter(
    (l) =>
      !needle ||
      [l.customer.full_name, l.customer.company, l.customer.phone_number, l.product_name]
        .filter(Boolean)
        .some((v) => v!.toLowerCase().includes(needle)),
  );
  const [selected, setSelected] = useState<string | null>(null);
  // Opened from a campaign: /live-calls?campaign=<id>&lead=<id>
  const [campaignId, setCampaignId] = useState<string | null>(null);
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    setCampaignId(params.get("campaign"));
    if (params.get("lead")) setSelected(params.get("lead"));
  }, []);
  const campaign = useLoad(`workspace-campaign-${campaignId ?? ""}`, () =>
    campaignId ? get<Campaign>(`campaigns/${campaignId}`) : Promise.resolve(null),
  );
  const activeCampaign = campaign.data && campaign.data.id === campaignId ? campaign.data : null;
  const lead = sorted.find((l) => l.id === selected) ?? sorted[0] ?? null;
  const detail = useLoad(`workspace-lead-${lead?.id ?? ""}`, () =>
    lead ? get<LeadDetail>(`crm/leads/${lead.id}`) : Promise.resolve(null),
  );
  const info = detail.data && lead && detail.data.id === lead.id ? detail.data : null;

  // --- the call: the lead's latest one, followed while it goes on ---
  const [callId, setCallId] = useState<string | null>(null);
  const [call, setCall] = useState<CallDetail | null>(null);
  const live = isActive(call);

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

  const reloadAfter = useRef(() => {});
  useEffect(() => {
    reloadAfter.current = () => {
      void detail.reload();
      void leads.reload();
    };
  });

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
          reloadAfter.current(); // the score and summary change after a call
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

  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!live) return;
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, [live]);
  const seconds = !call ? 0 : live ? (now - new Date(call.started_at).getTime()) / 1000 : (call.duration_s ?? 0);

  // --- starting and ending ---
  const [agreed, setAgreed] = useState(false);
  const [source, setSource] = useState("The customer asked us to call");
  const [purpose, setPurpose] = useState("");
  const start = useAction();
  const hang = useAction();
  useEffect(() => {
    setAgreed(false);
    setPurpose(
      activeCampaign?.purpose ?? (lead?.product_name ? `To tell them about the ${lead.product_name} they asked about` : ""),
    );
  }, [lead?.id, lead?.product_name, activeCampaign?.purpose]);

  const startCall = () =>
    start.act(async () => {
      const c = await post<Call>("crm/calls", {
        lead_id: lead!.id,
        consent_source: source.trim(),
        consent_obtained_at: new Date().toISOString(),
        purpose: purpose.trim() || null,
        ...(activeCampaign ? { campaign_id: activeCampaign.id } : {}),
      });
      setCall({ ...c, transcript: [] });
      setCallId(c.id);
    });
  const endCall = () => hang.act(() => post(`crm/calls/${call!.id}/hangup`));

  const end = useRef<HTMLDivElement>(null);
  const lines = call?.transcript.length ?? 0;
  useEffect(() => {
    end.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [lines]);

  const score = info?.score ?? lead?.score ?? 0;
  const heard = new Map((info?.objections ?? []).map((o) => [o.type, o.quote]));
  const replies = [...(playbook.data?.objections ?? [])].sort(
    (a, b) => Number(heard.has(b.objection)) - Number(heard.has(a.objection)),
  );

  return (
    <div className={s.root}>
      {/* Sidebar */}
      <aside className={s.sidebar}>
        <div className={s.logo}><LogoMark size={30} /> <span>Sales<b>Agent</b></span></div>
        {NAV.map((n) => (
          <Link key={n.href} href={n.href} className={`${s.navItem} ${n.href === "/live-calls" ? s.navActive : ""}`}>
            {n.label}
          </Link>
        ))}
      </aside>

      {/* Main */}
      <div className={s.main}>
        <div className={s.topbar}>
          <h2>Calling Sales Agent — Workspace</h2>
          <div className={s.user}>
            <div className={s.status}>
              <span className={`${s.dot} ${online ? "" : s.dotOff}`} /> {online ? "Online" : "Offline"}
            </div>
            <span dir="auto">{user.full_name}</span>
            <button type="button" className={s.link} onClick={() => void signOut()}>
              Sign out
            </button>
            <ThemeToggle />
          </div>
        </div>

        <div className={s.content}>
          {/* Leads */}
          <div className={s.leads}>
            <div className={s.sectionTitle}>Leads to Call · {sorted.length}</div>
            <input className={s.search} value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search name, company or product" />
            {leads.loading && !leads.data && <div className={s.empty}>Loading…</div>}
            {leads.error && <div className={s.empty} dir="auto">{leads.error}</div>}
            {leads.data && !sorted.length && <div className={s.empty}>No leads yet.</div>}
            {shown.map((l) => (
              <button
                key={l.id}
                type="button"
                className={`${s.leadCard} ${l.id === lead?.id ? s.leadSelected : ""}`}
                onClick={() => setSelected(l.id)}
              >
                <div className={s.leadTop}>
                  <span className={s.leadName} dir="auto">{customerName(l.customer)}</span>
                  <span className={`${s.score} ${l.score >= 70 ? "" : l.score >= 40 ? s.scoreMid : s.scoreLow}`}>{l.score}</span>
                </div>
                <div className={s.leadSub} dir="auto">{leadLine(l)}</div>
              </button>
            ))}
          </div>

          {/* Workspace */}
          <div className={s.workspace}>
            {lead ? (
              <>
                <div className={s.callHeader}>
                  <div className={s.callerInfo}>
                    <h3 dir="auto">{customerName(lead.customer)}</h3>
                    <p dir="auto">
                      {[lead.customer.phone_number !== customerName(lead.customer) ? lead.customer.phone_number : null, leadLine(lead)]
                        .filter(Boolean)
                        .join(" · ")}
                    </p>
                  </div>
                  <div>
                    <div className={`${s.callTimer} ${live ? "" : s.timerIdle}`}>{clock(seconds)}</div>
                    {call && <div className={s.callState}>{CALL_STATE[call.status] ?? call.status}</div>}
                    <div className={s.callActions}>
                      <button
                        type="button"
                        className={`${s.btn} ${s.btnGreen}`}
                        disabled={live || !agreed || source.trim().length < 3 || start.busy || !lead.customer.phone_number}
                        onClick={() => void startCall()}
                        title={!agreed ? "First confirm below that the customer agreed to this call" : undefined}
                      >
                        {start.busy ? "Calling…" : "Start Call"}
                      </button>
                      <button type="button" className={`${s.btn} ${s.btnRed}`} disabled={!live || hang.busy} onClick={() => void endCall()}>
                        End Call
                      </button>
                    </div>
                  </div>
                </div>

                {!live && (
                  <div className={s.consent}>
                    {activeCampaign && (
                      <p>
                        <span>Campaign: <b>{activeCampaign.name}</b> · {activeCampaign.strategy.name}
                          {activeCampaign.status !== "active" && ` · ${activeCampaign.status}: activate it to call`}</span>{" "}
                        <button type="button" className={s.btn} onClick={() => setCampaignId(null)}>Not for this call</button>
                      </p>
                    )}
                    <label>
                      <span>Reason for the call (the agent may say this)</span>
                      <input type="text" dir="auto" value={purpose} onChange={(e) => setPurpose(e.target.value)} maxLength={500} />
                    </label>
                    <label>
                      <span>How the customer agreed to be called</span>
                      <input type="text" dir="auto" value={source} onChange={(e) => setSource(e.target.value)} maxLength={300} />
                    </label>
                    <label className={s.check}>
                      <input type="checkbox" checked={agreed} onChange={(e) => setAgreed(e.target.checked)} />
                      The customer agreed to receive this call
                    </label>
                    {start.error && <div className={s.error} dir="auto">{start.error}</div>}
                  </div>
                )}
                {hang.error && <div className={s.error} dir="auto">{hang.error}</div>}

                <div className={s.transcript}>
                  {!call && <div className={s.empty}>No call with this lead yet. Start a call and the live transcript appears here.</div>}
                  {call && !lines && <div className={s.empty}>{live ? "Waiting for the customer to answer…" : "Nothing was said in this call."}</div>}
                  {call?.transcript.map((line, i) => (
                    <div key={i} className={`${s.msg} ${line.role === "agent" ? s.agent : s.customer}`}>
                      <span className={s.who}>{line.role === "agent" ? "Agent" : "Customer"}</span>
                      <span className={s.text} dir="auto">
                        {line.text}
                        <span className={s.time}>{new Date(line.at).toLocaleTimeString("en", { timeStyle: "short" })}</span>
                      </span>
                    </div>
                  ))}
                  <div ref={end} />
                </div>
              </>
            ) : (
              <div className={s.empty}>Choose a lead.</div>
            )}
          </div>

          {/* Right panel */}
          <div className={s.right}>
            <div className={s.card}>
              <h4>LEAD INFO</h4>
              <div className={s.kv}><span>Company</span><span dir="auto">{lead?.customer.company ?? "Not known"}</span></div>
              <div className={s.kv}><span>Product</span><span dir="auto">{lead?.product_name ?? "Not chosen yet"}</span></div>
              <div className={s.kv}><span>Budget</span><span dir="auto">{(lead && money(lead.budget_amount, lead.budget_currency)) ?? "Not known"}</span></div>
              <div className={s.kv}>
                <span>Stage</span>
                <span style={{ color: "var(--green)" }}>{lead ? (STAGE[lead.status] ?? lead.status) : "—"}</span>
              </div>
            </div>

            <div className={s.card}>
              <h4>LEAD SCORE</h4>
              <div className={s.kv}><span>From what the customer said</span><span>{score}%</span></div>
              <div className={s.signalBar}>
                <div
                  className={s.signalFill}
                  style={{ width: `${score}%`, background: score >= 70 ? undefined : score >= 40 ? "var(--amber)" : "var(--muted)" }}
                />
              </div>
              {info?.summary && <p className={s.note} dir="auto">{info.summary}</p>}
            </div>

            <div className={s.card}>
              <h4>OBJECTION BATTLECARDS</h4>
              {replies.map((o) => (
                <div key={o.objection} className={`${s.battlecard} ${heard.has(o.objection) ? s.battleHeard : ""}`}>
                  <span className={s.battleLabel}>&ldquo;{OBJECTION[o.objection] ?? o.objection}&rdquo; →</span>
                  <span className={s.battleReply} dir="auto">{o.reply}</span>
                  {heard.get(o.objection) && <span className={s.battleQuote}>Customer: &ldquo;{heard.get(o.objection)}&rdquo;</span>}
                </div>
              ))}
            </div>

            <div className={s.card}>
              <h4>NEXT STEP</h4>
              <div className={s.nextStep} dir="auto">{playbook.data?.next_step ?? "…"}</div>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
