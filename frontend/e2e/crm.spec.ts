import { expect, test, type Page } from "@playwright/test";

/**
 * CRM pages with a mocked backend: sign-in, lists with filters and pages, empty and
 * error states, adding a customer, changing a lead's status, and follow-ups.
 */

const USER = { id: "11111111-1111-4111-8111-111111111111", email: "owner@example.com", full_name: "Test Owner", role: "owner", is_active: true, last_login_at: null };
const CUSTOMER = {
  id: "22222222-2222-4222-8222-222222222222", full_name: "Sara Khan", phone_number: "+923001234567", email: "sara@example.com",
  company: "Khan Traders", notes: null, source: "Website", assigned_to: null, last_interaction_at: "2026-12-15T10:00:00Z",
  created_at: "2026-12-14T10:00:00Z", updated_at: "2026-12-14T10:00:00Z", do_not_call: true,
};
const LEAD = {
  id: "33333333-3333-4333-8333-333333333333", customer: CUSTOMER, status: "interested", assessment: "interested", score: 45,
  source: "Website", product_id: null, product_name: "AeroRun Earbuds", requirements: [{ text: "for running", kind: "need", source: "call", replaced: false }],
  objections: [], budget_amount: "80.00", budget_currency: "USD", timeline: null, buying_intent: "interested", assigned_to: null,
  wants_person: true, last_activity_at: "2026-12-15T10:00:00Z", created_at: "2026-12-14T10:00:00Z",
  score_factors: [{ key: "need", points: 20, max: 25, reason: "They said what they need." }], summary: "Wants earbuds.", orders: [],
};
const FOLLOW_UP = {
  id: "44444444-4444-4444-8444-444444444444", customer: CUSTOMER, lead_id: LEAD.id, kind: "email", status: "pending",
  due_at: "2026-12-10T10:00:00Z", overdue: true, notes: "Send the offer", assigned_to: USER.id, automatic: false, closed_at: null,
  created_at: "2026-12-09T10:00:00Z",
};
const CALL = {
  id: "55555555-5555-4555-8555-555555555555", customer: CUSTOMER, lead_id: LEAD.id, phone_number: "+923001234567", direction: "inbound",
  status: "completed", outcome: "customer_hung_up", started_at: "2026-12-15T10:00:00Z", ended_at: "2026-12-15T10:01:05Z", duration_s: 65,
  summary: "Wants earbuds.", handoff_status: "none", handoff_reason: null,
};
const ACTIVITY = [
  { id: "a1", kind: "lead_status", text: "Lead status: new → interested", data: {}, lead_id: LEAD.id, call_id: null, follow_up_id: null, actor_id: null, occurred_at: "2026-12-15T10:01:00Z" },
  { id: "a2", kind: "note", text: "Likes blue", data: {}, lead_id: null, call_id: null, follow_up_id: null, actor_id: USER.id, occurred_at: "2026-12-14T10:00:00Z" },
];

interface Sent {
  method: string;
  path: string;
  query: URLSearchParams;
  body: unknown;
}

async function mock(page: Page, over: Record<string, unknown> = {}, signedIn = true): Promise<Sent[]> {
  const sent: Sent[] = [];
  let inside = signedIn;
  const answers: Record<string, unknown> = {
    "auth/colleagues": [USER], "crm/reminders": { overdue: 1, due_soon: 0, items: [FOLLOW_UP] },
    "crm/customers": { items: [CUSTOMER], total: 60 }, [`crm/customers/${CUSTOMER.id}`]: CUSTOMER,
    [`crm/customers/${CUSTOMER.id}/timeline`]: { items: ACTIVITY, total: 2 }, "crm/leads": { items: [LEAD], total: 1 },
    [`crm/leads/${LEAD.id}`]: LEAD, "crm/calls": { items: [CALL], total: 1 },
    [`crm/calls/${CALL.id}`]: { ...CALL, transcript: [{ role: "customer", text: "I need earbuds", at: CALL.started_at }] },
    "crm/followups": { items: [FOLLOW_UP], total: 1 }, [`crm/followups/${FOLLOW_UP.id}`]: FOLLOW_UP, products: { items: [], total: 0 }, ...over,
  };
  await page.route(/\/api\/(auth|crm|products)/, async (route) => {
    const req = route.request();
    const url = new URL(req.url());
    const path = url.pathname.replace("/api/", "");
    sent.push({ method: req.method(), path, query: url.searchParams, body: req.postDataJSON() });
    if (path === "auth/login") {
      inside = (req.postDataJSON() as { password: string }).password === "correct";
      return inside ? route.fulfill({ json: USER }) : route.fulfill({ status: 401, json: { error: { code: "not_signed_in", message: "The e-mail address or the password is wrong." } } });
    }
    if (path === "auth/logout") {
      inside = false;
      return route.fulfill({ status: 204 });
    }
    if (!inside) return route.fulfill({ status: 401, json: { error: { code: "not_signed_in", message: "Please sign in." } } });
    if (path === "auth/me") return route.fulfill({ json: USER });
    const answer = answers[path];
    if (typeof answer === "number") return route.fulfill({ status: answer, json: { error: { code: "problem", message: "The database is down." } } });
    return route.fulfill({ json: answer });
  });
  return sent;
}

test("customer data is shown only after signing in", async ({ page }) => {
  await mock(page, {}, false);
  await page.goto("/customers");
  await expect(page.getByText("Sara Khan")).toHaveCount(0);
  // On small screens the sign-in form opens from the "Sign in" button.
  await expect(page.getByRole("button", { name: "Sign in", exact: true }).first()).toBeVisible();
  if (!(await page.getByLabel("E-mail address").isVisible())) await page.getByRole("button", { name: "Sign in", exact: true }).first().click();
  await page.getByLabel("E-mail address").fill("owner@example.com");
  await page.getByLabel("Password").fill("wrong");
  await page.locator("form").getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(page.getByText("The e-mail address or the password is wrong.")).toBeVisible();
  await page.getByLabel("Password").fill("correct");
  await page.locator("form").getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(page.getByRole("link", { name: "Sara Khan" })).toBeVisible();
  await expect(page.getByRole("link", { name: "1 overdue" })).toBeVisible();
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page.getByRole("button", { name: "Sign in", exact: true }).first()).toBeVisible();
  await expect(page.getByText("Sara Khan")).toHaveCount(0);
});

test("search, filter and pages of customers", async ({ page }) => {
  const sent = await mock(page);
  await page.goto("/customers");
  await expect(page.getByText("Do not call")).toBeVisible();
  await expect(page.getByText("1–25 of 60")).toBeVisible();
  await page.getByRole("button", { name: "Next", exact: true }).click();
  await expect.poll(() => sent.at(-1)?.query.get("offset")).toBe("25");
  await page.getByRole("searchbox").fill("sara");
  await expect.poll(() => sent.at(-1)?.query.get("q")).toBe("sara");
  expect(sent.at(-1)?.query.get("offset") ?? "0").toBe("0");
  await page.getByLabel("Assigned to").selectOption("nobody");
  await expect.poll(() => sent.at(-1)?.query.get("unassigned")).toBe("true");
});

test("empty and error states", async ({ page }) => {
  await mock(page, { "crm/customers": { items: [], total: 0 }, "crm/leads": 503 });
  await page.goto("/customers");
  await expect(page.getByText("No customers yet.", { exact: false })).toBeVisible();
  await page.goto("/leads");
  await expect(page.getByText("The database is down.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Try again" })).toBeVisible();
});

test("a duplicate customer links to the existing one", async ({ page }) => {
  await mock(page);
  await page.goto("/customers");
  await page.getByRole("button", { name: "Add customer" }).click();
  await page.getByLabel("Full name").fill("Sara");
  await page.route("**/api/crm/customers", (r) =>
    r.fulfill({ status: 409, json: { error: { code: "duplicate_customer", message: "A customer with this phone number already exists.", details: { customer_id: CUSTOMER.id } } } }),
  );
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByText("A customer with this phone number already exists.")).toBeVisible();
  await page.getByRole("link", { name: "Open the existing customer" }).click();
  await expect(page).toHaveURL(new RegExp(`/customers/${CUSTOMER.id}$`));
});

test("a customer with leads, calls, follow-ups and activity", async ({ page }) => {
  const sent = await mock(page);
  await page.goto(`/customers/${CUSTOMER.id}`);
  await expect(page.getByRole("heading", { name: "Sara Khan" })).toBeVisible();
  await expect(page.getByText("Do not call this customer.")).toBeVisible();
  await expect(page.getByText("Lead status: new → interested")).toBeVisible();
  await expect(page.getByText("Likes blue")).toBeVisible();
  await page.getByLabel("Text").fill("Called back");
  await page.getByRole("button", { name: "Add", exact: true }).click();
  await expect.poll(() => sent.find((s) => s.method === "POST" && s.path.endsWith("/notes"))?.body).toEqual({ text: "Called back", kind: "note" });
  // Nothing may be wider than the screen.
  expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
});

test("changing the status of a lead", async ({ page }) => {
  const sent = await mock(page);
  await page.goto(`/leads/${LEAD.id}`);
  await expect(page.getByText("The customer asked for a person.")).toBeVisible();
  await expect(page.getByText("They said what they need.")).toBeVisible();
  await page.getByRole("combobox", { name: "Status" }).selectOption("converted");
  await page.getByLabel("Order or invoice number").fill("SO-1");
  await page.getByRole("button", { name: "Change status" }).click();
  await expect.poll(() => sent.find((s) => s.method === "PUT")?.body).toEqual({ status: "converted", order_reference: "SO-1" });
});

test("call history with the transcript", async ({ page }) => {
  await mock(page);
  await page.goto("/call-history");
  await expect(page.getByText("1 min 5 s")).toBeVisible();
  await page.getByRole("table").getByRole("button").first().click();
  await expect(page.getByRole("dialog").getByText("I need earbuds")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog")).toHaveCount(0);
});

test("overdue follow-ups can be completed and planned", async ({ page }) => {
  const sent = await mock(page);
  await page.goto("/follow-ups");
  await expect(page.getByRole("table").getByText("Overdue")).toBeVisible();
  await page.getByRole("button", { name: "Complete" }).click();
  await expect.poll(() => sent.find((s) => s.method === "PUT")?.body).toEqual({ status: "completed" });
  await page.getByRole("button", { name: "Plan follow-up" }).click();
  await page.getByRole("dialog").getByRole("button", { name: /Sara Khan/ }).click();
  await page.getByRole("textbox", { name: "Notes" }).fill("Ask about size");
  await page.getByRole("button", { name: "Save" }).click();
  await expect.poll(() => (sent.find((s) => s.method === "POST" && s.path === "crm/followups")?.body as { notes?: string })?.notes).toBe("Ask about size");
});
