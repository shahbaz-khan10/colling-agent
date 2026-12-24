"use client";

import { useState } from "react";

import { Bars, TimeChart, count } from "@/components/analytics/charts";
import { Choose, FilterBar, useQuery, type Query } from "@/components/analytics/filters";
import { Export, FunnelCard, PeriodNote, Ready, Tile, length, money, rate, seconds } from "@/components/analytics/parts";
import { Card } from "@/components/Card";
import { useDelayed, useLoad } from "@/components/crm/hooks";
import { LeadTable, Table } from "@/components/crm/lists";
import { Empty, PAGE_SIZE, Pager, input, words } from "@/components/crm/ui";
import { PageHeader } from "@/components/PageHeader";
import { get } from "@/lib/crmClient";
import type {
  AgentAnalytics, AgentPoint, CallAnalytics, CallPoint, Funnel, LeadAnalytics, Overview, ReportPreview, SalesAnalytics, SalesPoint, Timing,
} from "@/types/analytics";

const tiles = "grid grid-cols-2 gap-3 sm:gap-4 lg:grid-cols-4";
const pair = "mt-6 grid gap-6 lg:grid-cols-2 [&>*]:min-w-0";
const cell = "py-2.5 pr-4 align-top";

const ANSWERED = [
  { label: "Answered", value: (p: CallPoint) => p.answered },
  { label: "Missed", value: (p: CallPoint) => p.missed },
  { label: "Not reached", value: (p: CallPoint) => p.not_reached },
  { label: "Failed", value: (p: CallPoint) => p.failed },
];
const LEADS = [
  { label: "New", value: (p: SalesPoint) => p.new_leads },
  { label: "Qualified", value: (p: SalesPoint) => p.qualified },
  { label: "Converted", value: (p: SalesPoint) => p.converted },
  { label: "Lost", value: (p: SalesPoint) => p.lost },
];
const inSeconds = (ms: number | null) => (ms === null ? null : ms / 1000);
const TIMES = [
  { label: "Response time", value: (p: AgentPoint) => inSeconds(p.response_ms) },
  { label: "Speech recognition", value: (p: AgentPoint) => inSeconds(p.stt_ms) },
  { label: "Ollama", value: (p: AgentPoint) => inSeconds(p.ollama_ms) },
  { label: "Speech generation", value: (p: AgentPoint) => inSeconds(p.tts_ms) },
];

function useFigures<T>(path: string, query: Query, extra: Record<string, string | number> = {}) {
  const params = { ...query.filters, ...extra };
  return useLoad(JSON.stringify(params), () => get<T>(`analytics/${path}`, params));
}

export function DashboardPage() {
  const query = useQuery();
  const overview = useFigures<Overview>("overview", query);
  const calls = useFigures<CallAnalytics>("calls", query, { bucket: query.bucket });
  const funnel = useFigures<Funnel>("conversion-funnel", query);
  return (
    <>
      <PageHeader title="Dashboard" description="Calls, leads and confirmed sales." />
      <FilterBar query={query} buckets />
      <Ready load={overview}>
        {({ metrics: m, confirmed_revenue, period }) => (
          <>
            <PeriodNote period={period} compare />
            <dl className={tiles}>
              <Tile label="Total calls" metric={m.total_calls} icon="phone" accent="brand" />
              <Tile label="Answered calls" icon="phone" accent="emerald" metric={m.answered_calls} />
              <Tile label="Missed calls" icon="clock" accent="amber" metric={m.missed_calls} upIsGood={false} />
              <Tile label="Failed calls" icon="close" accent="red" metric={m.failed_calls} upIsGood={false} />
              <Tile label="Customers not reached" icon="users" accent="amber" metric={m.not_reached_calls} upIsGood={false} />
              <Tile label="Total call time" icon="waveform" accent="sky" metric={m.talk_seconds} format={length} />
              <Tile label="Total customers" icon="users" accent="sky" metric={m.total_customers} />
              <Tile label="New leads" icon="target" accent="violet" metric={m.new_leads} />
              <Tile label="Interested leads" icon="sparkles" accent="violet" metric={m.interested_leads} />
              <Tile label="Qualified leads" icon="shield" accent="emerald" metric={m.qualified_leads} />
              <Tile label="Converted leads" icon="chart" accent="emerald" metric={m.converted_leads} />
              <Tile
                label="Confirmed sales" metric={m.confirmed_sales} icon="cart" accent="emerald"
                note={confirmed_revenue.length ? money(confirmed_revenue) : "Only orders with a reference number"}
              />
            </dl>
          </>
        )}
      </Ready>
      <div className={pair}>
        <Card title="Calls">
          <Ready load={calls}>
            {(d) => <TimeChart title="Calls" points={d.trend} series={ANSWERED} bucket={query.bucket} kind="columns" empty="No calls in this period." />}
          </Ready>
        </Card>
        <Ready load={funnel}>{(d) => <FunnelCard funnel={d} query={query} />}</Ready>
      </div>
    </>
  );
}

export function SalesPage() {
  const query = useQuery();
  const sales = useFigures<SalesAnalytics>("sales", query, { bucket: query.bucket });
  const funnel = useFigures<Funnel>("conversion-funnel", query);
  return (
    <>
      <PageHeader title="Sales" description="What became of your leads, and which sales are confirmed." />
      <FilterBar query={query} buckets />
      <Ready load={sales}>
        {(d) => (
          <>
            <PeriodNote period={d.period} />
            <dl className={tiles}>
              <Tile label="New leads" value={count(d.new_leads)} />
              <Tile label="Qualified leads" value={count(d.qualified)} />
              <Tile label="Converted leads" value={count(d.converted)} />
              <Tile label="Lost leads" value={count(d.lost)} />
              <Tile label="Conversion rate" value={rate(d.conversion_rate)} note="New leads of this period that are converted now" />
              <Tile label="Want to buy" value={count(d.purchase_intent)} note="Said so in a call. These are not sales." />
              <Tile label="Confirmed sales" value={count(d.confirmed_sales)} note="Orders with a reference number" />
              <Tile label="Confirmed amount" value={money(d.confirmed_revenue) || "None"} note="Orders whose amount was reported" />
            </dl>
            <div className={pair}>
              <Card title="Leads over time">
                <TimeChart title="Leads over time" points={d.trend} series={LEADS} bucket={query.bucket} kind="lines" empty="No leads in this period." />
              </Card>
              <Card title="Confirmed sales over time">
                <TimeChart
                  title="Confirmed sales over time" points={d.trend} bucket={query.bucket} kind="columns" empty="No confirmed sales in this period."
                  series={[{ label: "Confirmed sales", value: (p) => p.confirmed_sales }]}
                />
              </Card>
              <Ready load={funnel}>{(f) => <FunnelCard funnel={f} query={query} />}</Ready>
              <Card title="Reported results">
                <Bars items={d.outcomes} name={words} empty="No results were reported in this period." />
              </Card>
            </div>
            <Card title="Products" className="mt-6">
              {d.products.length === 0 ? (
                <Empty>No product was discussed or sold in this period.</Empty>
              ) : (
                <div className="relative overflow-x-auto">
                  <Table head={["Product", "Interested leads", "Confirmed sales", "Confirmed amount"]}>
                    {d.products.map((p) => (
                      <tr key={p.product_id ?? "none"}>
                        <td className={`${cell} font-medium text-slate-900`}>{p.name}</td>
                        <td className={`${cell} tabular-nums`}>{count(p.interested_leads)}</td>
                        <td className={`${cell} tabular-nums`}>{count(p.confirmed_sales)}</td>
                        <td className={`${cell} tabular-nums`}>{money(p.revenue)}</td>
                      </tr>
                    ))}
                  </Table>
                </div>
              )}
            </Card>
          </>
        )}
      </Ready>
      <Leads key={query.key + query.get("stage")} query={query} />
    </>
  );
}

const STAGES: [string, string][] = [
  ["", "All new leads"], ["contacted", "Contacted or further"], ["interested", "Interested or further"], ["qualified", "Qualified or further"],
  ["converted", "Converted"],
];

function Leads({ query }: { query: Query }) {
  const [text, setText] = useState("");
  const [offset, setOffset] = useState(0);
  const q = useDelayed(text);
  const stage = query.get("stage") === "new" ? "" : query.get("stage"); // every new lead has reached "new"
  const list = useFigures<LeadAnalytics>("leads", query, { stage, q, offset, limit: PAGE_SIZE });
  return (
    <div id="leads" className="mt-6 scroll-mt-20">
      <Card title="New leads of this period">
        <div className="mb-4 flex flex-col gap-2 sm:flex-row sm:flex-wrap sm:items-center">
          <input
            type="search" aria-label="Search leads" placeholder="Search name, company, product" value={text}
            onChange={(e) => {
              setText(e.target.value);
              setOffset(0);
            }}
            className={`${input} sm:max-w-xs`}
          />
          <Choose label="Stage reached" value={stage} onChange={(v) => query.set({ stage: v })} options={STAGES} />
        </div>
        <Ready load={list}>
          {(d) =>
            d.total === 0 ? (
              <Empty>{q || stage ? "Nothing matches the filter." : "No new leads in this period."}</Empty>
            ) : (
              <>
                <p className="mb-2 text-sm text-slate-600">
                  {count(d.total)} {d.total === 1 ? "lead" : "leads"}, average score {d.average_score ?? 0}
                </p>
                <div className="relative overflow-x-auto">
                  <LeadTable leads={d.items} />
                </div>
                <Pager offset={offset} total={d.total} onChange={setOffset} />
              </>
            )
          }
        </Ready>
      </Card>
    </div>
  );
}

const TABS = [["calls", "Calls"], ["agent", "AI agent"], ["reports", "Reports"]] as const;

export function AnalyticsPage() {
  const query = useQuery();
  const tab = TABS.find(([id]) => id === query.get("tab"))?.[0] ?? "calls";
  return (
    <>
      <PageHeader title="Analytics" description="Calls, the measured performance of the AI agent, and reports." />
      <nav aria-label="Analytics" className="mb-4 flex gap-1 border-b border-slate-200">
        {TABS.map(([id, label]) => (
          <button
            key={id} type="button" aria-current={id === tab ? "page" : undefined} onClick={() => query.set({ tab: id === "calls" ? "" : id })}
            className={`-mb-px border-b-2 px-3 py-2 text-sm font-medium ${id === tab ? "border-brand-600 text-brand-700" : "border-transparent text-slate-600 hover:text-slate-900"}`}
          >
            {label}
          </button>
        ))}
      </nav>
      <FilterBar query={query} buckets={tab !== "reports"} />
      {tab === "calls" && <Calls query={query} />}
      {tab === "agent" && <Agent query={query} />}
      {tab === "reports" && <Reports query={query} />}
    </>
  );
}

function Calls({ query }: { query: Query }) {
  const calls = useFigures<CallAnalytics>("calls", query, { bucket: query.bucket });
  const none = "No calls in this period.";
  return (
    <Ready load={calls}>
      {({ totals: t, ...d }) => (
        <>
          <PeriodNote period={d.period} />
          <dl className={tiles}>
            <Tile label="Total calls" value={count(t.total)} note={`${count(t.inbound)} incoming, ${count(t.outbound)} outgoing`} />
            <Tile label="Answered" value={count(t.answered)} note={t.total ? `${Math.round((100 * t.answered) / t.total)}% of all calls` : undefined} />
            <Tile
              label="Not answered" value={count(t.missed + t.not_reached + t.failed)}
              note={`${count(t.missed)} missed, ${count(t.not_reached)} not reached, ${count(t.failed)} failed`}
            />
            <Tile label="Average length" value={t.average_seconds === null ? "No data" : length(t.average_seconds)} note="Of answered calls" />
          </dl>
          <div className={pair}>
            <Card title="Answered and unanswered calls">
              <TimeChart title="Answered and unanswered calls" points={d.trend} series={ANSWERED} bucket={query.bucket} kind="columns" empty={none} />
            </Card>
            <Card title="Incoming and outgoing calls">
              <TimeChart
                title="Incoming and outgoing calls" points={d.trend} bucket={query.bucket} kind="columns" empty={none}
                series={[{ label: "Incoming", value: (p) => p.inbound }, { label: "Outgoing", value: (p) => p.outbound }]}
              />
            </Card>
            <Card title="How calls ended">
              <Bars items={d.outcomes} name={words} empty={none} />
            </Card>
            <Card title="Why calls were not answered">
              <Bars items={d.failure_reasons} name={words} empty="No unanswered or failed calls in this period." />
            </Card>
          </div>
          <Card title="Average call length" className="mt-6">
            <TimeChart
              title="Average call length" points={d.trend} bucket={query.bucket} kind="lines" whole={false} format={(v) => `${Math.round(v)} s`}
              empty="No answered calls in this period." series={[{ label: "Average length", value: (p) => p.average_seconds }]}
            />
          </Card>
        </>
      )}
    </Ready>
  );
}

function Agent({ query }: { query: Query }) {
  const agent = useFigures<AgentAnalytics>("agent-performance", query, { bucket: query.bucket });
  return (
    <Ready load={agent}>
      {({ totals: t, ...d }) => (
        <>
          <PeriodNote period={d.period} />
          <dl className={tiles}>
            <Tile label="Calls handled by the AI" value={count(t.handled)} />
            <Tile
              label="Completed conversations" value={rate(d.completion_rate)}
              note={`${count(t.successful)} completed, ${count(t.silent)} where the customer said nothing`}
            />
            <Tile label="Failed conversations" value={count(t.failed)} note="Ended by a technical problem" />
            <Tile label="Average response time" value={seconds(d.response.average_ms)} note={`Measured on ${count(d.response.count)} answers`} />
            <Tile
              label="Interrupted answers" value={count(t.interrupted)}
              note={d.interruption_rate === null ? "No spoken answers" : `${d.interruption_rate}% of ${count(t.replies)} answers`}
            />
            <Tile label="Asked for a person" value={count(t.handoffs_requested)} note={`${count(t.handoffs_completed)} connected, ${count(d.handoffs_failed)} failed`} />
          </dl>
          <Card title="Time per answer" className="mt-6">
            <TimeChart
              title="Time per answer" points={d.trend} series={TIMES} bucket={query.bucket} kind="lines" whole={false}
              format={(v) => `${Number(v.toFixed(2))} s`} empty="Nothing was measured in this period."
            />
          </Card>
          <div className={pair}>
            <Card title="Measured times">
              <div className="relative overflow-x-auto">
                <Table head={["Step", "Average", "Median", "95% below", "Measured"]}>
                  {STEPS.map(([name, what, key]) => (
                    <tr key={name}>
                      <td className={cell}>
                        <span className="font-medium text-slate-900">{name}</span>
                        <span className="block text-xs text-slate-500">{what}</span>
                      </td>
                      {([d[key].average_ms, d[key].median_ms, d[key].p95_ms] as Timing["average_ms"][]).map((ms, i) => (
                        <td key={i} className={`${cell} whitespace-nowrap tabular-nums`}>
                          {seconds(ms)}
                        </td>
                      ))}
                      <td className={`${cell} tabular-nums`}>{count(d[key].count)}</td>
                    </tr>
                  ))}
                </Table>
              </div>
            </Card>
            <Card title="Errors during calls">
              <Bars items={d.errors} name={words} empty="No errors in this period." />
            </Card>
          </div>
        </>
      )}
    </Ready>
  );
}

const STEPS = [
  ["Response time", "From the end of the customer's speech to the first sound", "response"],
  ["Speech recognition", "From speech to text", "stt"],
  ["Ollama", "Writing the answer", "ollama"],
  ["Speech generation", "Until the first part is ready", "tts"],
] as const;

const REPORTS: [string, string][] = [
  ["daily_calls", "Daily calling report"],
  ["weekly_calls", "Weekly calling report"],
  ["monthly_sales", "Monthly sales report"],
  ["lead_performance", "Lead performance report"],
  ["agent_performance", "AI agent performance report"],
];

function Reports({ query }: { query: Query }) {
  const type = REPORTS.find(([id]) => id === query.get("report"))?.[0] ?? "daily_calls";
  return (
    <Card>
      <div className="mb-4 flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
        <Choose label="Report" value={type} onChange={(v) => query.set({ report: v === "daily_calls" ? "" : v })} options={REPORTS} />
        <Export key={type} type={type} query={query} />
      </div>
      <Preview key={query.key + type} type={type} query={query} />
    </Card>
  );
}

function Preview({ type, query }: { type: string; query: Query }) {
  const [offset, setOffset] = useState(0);
  const report = useFigures<ReportPreview>("reports", query, { type, offset, limit: PAGE_SIZE });
  const show = (value: string | number | null) => (typeof value === "string" ? value.replace(/^(\d{4}-\d\d-\d\d)T/, "$1 ") : value);
  return (
    <Ready load={report}>
      {(d) => (
        <>
          <PeriodNote period={d.period} />
          {d.total === 0 ? (
            <Empty>The report has no rows for these filters.</Empty>
          ) : (
            <div className="relative overflow-x-auto">
              <Table head={d.columns}>
                {d.rows.map((row, i) => (
                  <tr key={i}>
                    {row.map((value, j) => (
                      <td key={j} className={`${cell} whitespace-nowrap tabular-nums`}>
                        {show(value)}
                      </td>
                    ))}
                  </tr>
                ))}
              </Table>
            </div>
          )}
          <Pager offset={offset} total={d.total} onChange={setOffset} />
        </>
      )}
    </Ready>
  );
}
