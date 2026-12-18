import type { Page } from "@playwright/test";

/** A signed-in user for pages whose backend is mocked. */
export async function signedIn(page: Page, role = "owner"): Promise<void> {
  const user = { id: "11111111-1111-4111-8111-111111111111", email: "owner@example.com", full_name: "Test Owner", role, is_active: true, last_login_at: null };
  await page.route("**/api/auth/me", (r) => r.fulfill({ json: user }));
  await page.route("**/api/auth/colleagues", (r) => r.fulfill({ json: [user] }));
  await page.route("**/api/crm/reminders", (r) => r.fulfill({ json: { overdue: 0, due_soon: 0, items: [] } }));
}
