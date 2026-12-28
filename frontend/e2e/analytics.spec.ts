import { expect, test, type Page } from "@playwright/test";

/**
 * Dashboard, sales and analytics pages with a mocked backend: figures, filters that reach
 * every request, the funnel and the leads behind it, charts, exports, empty and error states.
 */

const USER = { id: "11111111-1111-4111-8111-111111111111", email: "owner@example.com", full_name: "Test Owner", role: "owner", is_active: true, last_login_at: null };
const PERIOD = {
  first_day: "2026-03-01", last_day: "2026-03-03", previous_from: "2026-02-25T19:00:00Z", previous_to: "2026-02-28T19:00:00Z",
  timezone: "Asia/Karachi", generated_at: "2026-03-03T10:00:00Z",
};
const metric = (value: number, previous: number | null = null, change_percent: number | null = null) => ({ value, previous, change_percent });
const OVERVIEW = {
  period: PERIOD,
  metrics: {
    total_calls: metric(120, 100, 20), answered_calls: metric(90, 100, -10), missed_calls: metric(12, 10, 20), not_reached_calls: metric(10),
    failed_calls: metric(8, 0), talk_seconds: metric(7260, 3600, 101.7), total_customers: metric(40), new_leads: metric(10), interested_leads: metric(6),
    qualified_leads: metric(4), converted_leads: metric(2), confirmed_sales: metric(1),
  },
  confirmed_revenue: [{ currency: "PKR", amount: 4500 }],
};
const call = (start: string, n: number) => ({
  start, total: n * 4, inbound: n * 3, outbound: n, answered: n, missed: n, not_reached: n, failed: n, talk_seconds: 60 * n, average_seconds: n ? 60 : null,
});
const CALLS = {
  period: PERIOD, totals: call("2026-03-01", 5), trend: [call("2026-03-01", 2), call("2026-03-02", 0), call("2026-03-03", 3)],
  outcomes: [{ key: "customer_hung_up", count: 12 }, { key: "busy", count: 8 }], failure_reasons: [{ key: "SIP 503", count: 5 }],
};
const FUNNEL = {
  period: PERIOD, lost: 1,
  stages: [["new", 10], ["contacted", 8], ["interested", 6], ["qualified", 4], ["converted", 2]].map(([stage, n]) => ({
    stage, count: n, percent_of_new: Number(n) * 10, percent_of_previous: stage === "new" ? null : 75,
  })),
};
const sale = (start: string, n: number) => ({ start, new_leads: n, qualified: n, converted: 1, lost: 0, confirmed_sales: n ? 1 : 0, revenue: {} });
const SALES = {
  period: PERIOD, new_leads: 10, qualified: 4, converted: 2, lost: 1, conversion_rate: 20, purchase_intent: 3, confirmed_sales: 1,
  confirmed_revenue: [{ currency: "PKR", amount: 4500 }], outcomes: [{ key: "purchase", count: 1 }],
  products: [{ product_id: "p1", name: "AeroRun Earbuds", interested_leads: 5, confirmed_sales: 1, revenue: [{ currency: "PKR", amount: 4500 }] }],
  trend: [sale("2026-03-01", 4), sale("2026-03-02", 6)],
};
const LEAD = {
  id: "33333333-3333-4333-8333-333333333333", customer: { id: "22222222-2222-4222-8222-222222222222", full_name: "Sara Khan", phone_number: null, company: null },
  status: "qualified", score: 45, product_name: "AeroRun Earbuds", assigned_to: null, last_activity_at: null, created_at: "2026-03-01T10:00:00Z",
};
const timing = (average_ms: number | null) => ({ count: average_ms ? 9 : 0, average_ms, median_ms: average_ms, p95_ms: average_ms });
const turn = (start: string, ms: number | null) => ({
  start, handled: 1, successful: 1, failed: 0, silent: 0, handoffs_requested: 0, handoffs_completed: 0, replies: 4, interrupted: 1,
  response_ms: ms, stt_ms: ms && 200, ollama_ms: ms && 900, tts_ms: ms && 700,
});
const AGENT = {
  period: PERIOD, totals: { ...turn("2026-03-01", 2100), handled: 8, successful: 6, failed: 1, silent: 1, handoffs_requested: 2, handoffs_completed: 1 },
  handoffs_failed: 1, completion_rate: 75, interruption_rate: 25, response: timing(2100), stt: timing(200), ollama: timing(900), tts: timing(700),
  errors: [], trend: [turn("2026-03-01", 2100), turn("2026-03-02", null), turn("2026-03-03", 1900)],
};
const REPORT = { period: PERIOD, columns: ["Day", "Calls"], rows: [["2026-03-01", 8], ["2026-03-02", 0]], total: 60 };
const CHOICES = { products: [{ value: "99999999-9999-4999-8999-999999999999", label: "AeroRun Earbuds" }], call_outcomes: [{ value: "busy", label: "Busy" }] };

interface Sent {
  path: string;
  query: URLSearchParams;
}

async function mock(page: Page, over: Record<string, unknown> = {}, signedIn = true): Promise<Sent[]> {
  const sent: Sent[] = [];
  const answers: Record<string, unknown> = {
    overview: OVERVIEW, calls: CALLS, "conversion-funnel": FUNNEL, sales: SALES, leads: { period: PERIOD, items: [LEAD], total: 30, by_status: [], by_source: [], average_score: 45 },
    "agent-performance": AGENT, filters: CHOICES, reports: REPORT, ...over,
  };
  await page.route(/\/api\/(auth|crm|analytics)\//, async (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname.replace("/api/", "");
    if (!signedIn) return route.fulfill({ status: 401, json: { error: { code: "not_signed_in", message: "Please sign in." } } });
    if (path === "auth/me") return route.fulfill({ json: USER });
    if (path === "auth/colleagues") return route.fulfill({ json: [USER] });
    if (path === "crm/reminders") return route.fulfill({ json: { overdue: 0, due_soon: 0, items: [] } });
    const name = path.replace("analytics/", "");
    sent.push({ path: name, query: url.searchParams });
    const answer = answers[name];
    if (typeof answer === "number") return route.fulfill({ status: answer, json: { error: { code: "problem", message: "The database is down." } } });
    const format = url.searchParams.get("format");
    if (format) {
      return route.fulfill({ body: "Day,Calls\r\n", headers: { "Content-Type": "text/csv", "Content-Disposition": `attachment; filename="daily_calls_x.${format}"` } });
    }
    return route.fulfill({ json: answer });
  });
  return sent;
}

const tile = (page: Page, label: string) => page.locator("dl > div").filter({ has: page.locator("dt", { hasText: new RegExp(`^${label}$`) }) });

test("business figures need a login", async ({ page }) => {
  const sent = await mock(page, {}, false);
  for (const path of ["/", "/sales", "/analytics"]) {
    await page.goto(path);
    await expect(page.getByRole("button", { name: "Sign in", exact: true }).first()).toBeVisible();
  }
  expect(sent).toHaveLength(0);
});

test("the dashboard shows figures with honest comparisons", async ({ page }) => {
  await mock(page);
  await page.goto("/");
  await expect(tile(page, "Total calls")).toContainText("120");
  await expect(tile(page, "Total calls")).toContainText("▲ +20%");
  await expect(tile(page, "Answered calls")).toContainText("▼ -10%");
  await expect(tile(page, "Missed calls").getByText("▲ +20%")).toHaveClass(/text-red/); // more missed calls is bad
  await expect(tile(page, "Failed calls")).toContainText("0 in the period before");
  await expect(tile(page, "New leads")).toContainText("No earlier data");
  await expect(tile(page, "Total call time")).toContainText("2 h 1 min");
  await expect(tile(page, "Confirmed sales")).toContainText("PKR 4,500");
  await expect(page.getByText("1 Mar 2026 to 3 Mar 2026, compared with 26 Feb 2026 to 28 Feb 2026")).toBeVisible();
});

test("filters reach every figure and stay in the address", async ({ page }) => {
  const sent = await mock(page);
  await page.goto("/");
  await expect(tile(page, "Total calls")).toBeVisible();
  sent.length = 0;
  await page.getByLabel("Period").selectOption("7d");
  await page.getByLabel("Product").selectOption({ label: "AeroRun Earbuds" });
  await page.getByLabel("Lead status").selectOption("qualified");
  await page.getByLabel("Call outcome").selectOption("busy");
  for (const path of ["overview", "calls", "conversion-funnel"]) {
    await expect.poll(() => Object.fromEntries(sent.filter((s) => s.path === path).at(-1)?.query ?? [])).toMatchObject({
      period: "7d", product_id: CHOICES.products[0].value, lead_status: "qualified", call_outcome: "busy",
    });
  }
  await page.reload();
  await expect(page.getByLabel("Lead status")).toHaveValue("qualified");
  await page.getByRole("button", { name: "Clear filters" }).click();
  await expect(page).toHaveURL(/\/$/);
});

test("custom dates are sent only when they make sense", async ({ page }) => {
  const sent = await mock(page);
  await page.goto("/");
  await page.getByLabel("Period").selectOption("custom");
  await page.getByLabel("First day").fill("2026-03-01");
  await page.getByLabel("Last day").fill("2026-03-31");
  await expect.poll(() => Object.fromEntries(sent.filter((s) => s.path === "overview").at(-1)?.query ?? [])).toEqual({
    period: "custom", date_from: "2026-03-01", date_to: "2026-03-31",
  });
  const before = sent.length;
  await page.getByLabel("Last day").fill("2026-02-01");
  await expect(page.getByText("The first day is after the last day.")).toBeVisible();
  expect(sent.length).toBe(before);
});

test("a funnel stage opens the leads behind it", async ({ page }) => {
  const sent = await mock(page);
  await page.goto("/?period=month");
  await page.getByRole("link", { name: /Qualified/ }).click();
  await expect(page).toHaveURL(/\/sales\?period=month&stage=qualified#leads/);
  await expect(page.getByRole("link", { name: "Sara Khan" })).toBeVisible();
  await expect(page.getByLabel("Stage reached")).toHaveValue("qualified");
  expect(Object.fromEntries(sent.filter((s) => s.path === "leads").at(-1)!.query)).toMatchObject({ period: "month", stage: "qualified" });
  await page.getByRole("button", { name: "Next", exact: true }).click();
  await expect.poll(() => sent.filter((s) => s.path === "leads").at(-1)!.query.get("offset")).toBe("25");
  await page.getByLabel("Search leads").fill("sara");
  await expect.poll(() => sent.filter((s) => s.path === "leads").at(-1)!.query.get("q")).toBe("sara");
  await expect(page.getByText("1–25 of 30")).toBeVisible(); // a search starts at the first page
});

test("wanting to buy and a confirmed sale are separate figures", async ({ page }) => {
  await mock(page);
  await page.goto("/sales");
  await expect(tile(page, "Want to buy")).toContainText("3");
  await expect(tile(page, "Want to buy")).toContainText("These are not sales");
  await expect(tile(page, "Confirmed sales")).toContainText("1");
  await expect(tile(page, "Conversion rate")).toContainText("20%");
  await expect(page.getByRole("row", { name: /AeroRun Earbuds 5 1 PKR 4,500/ })).toBeVisible();
});

test("charts can be read by pointer, keyboard and table", async ({ page }) => {
  const sent = await mock(page);
  await page.goto("/analytics");
  const chart = page.getByRole("img", { name: /^Answered and unanswered calls/ });
  await chart.hover({ position: { x: 60, y: 100 } });
  await expect(page.getByRole("status").filter({ hasText: "1 Mar 2026" })).toContainText("2Answered");
  await page.mouse.move(0, 0);
  await chart.focus();
  await page.keyboard.press("End");
  await expect(page.getByRole("status").filter({ hasText: "3 Mar 2026" })).toContainText("3Missed");
  await page.getByText("Show as table").first().click();
  await expect(page.getByRole("row", { name: "3 Mar 2026 3 3 3 3" })).toBeVisible();
  await expect(page.getByText("SIP 503")).toBeVisible();
  await page.getByLabel("Group by").selectOption("week");
  await expect.poll(() => sent.filter((s) => s.path === "calls").at(-1)!.query.get("bucket")).toBe("week");
});

test("AI performance shows measured times", async ({ page }) => {
  await mock(page);
  await page.goto("/analytics");
  await page.getByRole("button", { name: "AI agent" }).click();
  await expect(tile(page, "Average response time")).toContainText("2.10 s");
  await expect(tile(page, "Completed conversations")).toContainText("75%");
  await expect(tile(page, "Interrupted answers")).toContainText("25% of 4 answers");
  await expect(tile(page, "Asked for a person")).toContainText("1 connected, 1 failed");
  await expect(page.getByRole("row", { name: /Ollama.*0\.90 s 0\.90 s 0\.90 s 9/ })).toBeVisible();
  await page.getByText("Show as table").click();
  await expect(page.getByRole("row", { name: /2 Mar 2026 No data/ })).toBeVisible(); // not zero
});

test("reports have a preview with pages, and export with the active filters", async ({ page }) => {
  const sent = await mock(page);
  await page.goto("/analytics?tab=reports&period=7d&lead_status=lost");
  await expect(page.getByRole("cell", { name: "2026-03-01" })).toBeVisible();
  await expect(page.getByText("1–25 of 60")).toBeVisible();
  await page.getByLabel("Report").selectOption("agent_performance");
  await expect.poll(() => sent.at(-1)!.query.get("type")).toBe("agent_performance");
  for (const [button, format] of [["Export CSV", "csv"], ["Export Excel", "xlsx"]]) {
    const download = page.waitForEvent("download");
    await page.getByRole("button", { name: button }).click();
    expect((await download).suggestedFilename()).toBe(`daily_calls_x.${format}`);
    expect(Object.fromEntries(sent.at(-1)!.query)).toEqual({ period: "7d", lead_status: "lost", type: "agent_performance", format });
  }
});

test("a failed export says so", async ({ page }) => {
  await mock(page, { reports: 500 });
  await page.goto("/analytics?tab=reports");
  await page.getByRole("button", { name: "Export CSV" }).click();
  await expect(page.getByRole("alert").filter({ hasText: "The database is down." }).first()).toBeVisible();
});

test("empty data and errors are explained", async ({ page }) => {
  const zero = CALLS.trend.map((p) => call(p.start, 0));
  await mock(page, {
    overview: 503, calls: { ...CALLS, totals: call("2026-03-01", 0), trend: zero, outcomes: [], failure_reasons: [] },
    "conversion-funnel": { ...FUNNEL, stages: FUNNEL.stages.map((s) => ({ ...s, count: 0, percent_of_new: null })) },
  });
  await page.goto("/");
  await expect(page.getByRole("alert").filter({ hasText: "The database is down." })).toBeVisible();
  await expect(page.getByRole("button", { name: "Try again" })).toBeVisible();
  await expect(page.getByText("No calls in this period.")).toBeVisible();
  await expect(page.getByText("No new leads in this period.")).toBeVisible();
  await page.goto("/analytics");
  await expect(tile(page, "Average length")).toContainText("No data");
});

test("no page is wider than the screen, and system health is still there", async ({ page }) => {
  await mock(page);
  for (const path of ["/", "/sales", "/analytics", "/analytics?tab=agent", "/analytics?tab=reports"]) {
    await page.goto(path);
    await expect(page.getByText("1 Mar 2026 to 3 Mar 2026").first()).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth), path).toBeLessThanOrEqual(0);
  }
  await page.goto("/system");
  await expect(page.getByRole("heading", { name: "System", exact: true })).toBeVisible();
});
