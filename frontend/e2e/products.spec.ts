import { expect, test, type Page, type Route } from "@playwright/test";

import { signedIn } from "./signedIn";

/**
 * Products page with a mocked backend: empty state, adding and editing a
 * product, import results and row errors, knowledge search, and the
 * embedding-outage state. These check the UI, not retrieval quality.
 */

const HEALTH = {
  status: "ok", enabled: true, embedding_model: "bge-m3", embedding_reachable: true, embedding_dimensions: 1024,
  embedding_error: null, vector_store: "PostgreSQL", products: 1, active_products: 1, documents: 0, chunks: 5,
  embedded_chunks: 5, pending_chunks: 0, other_model_chunks: 0, min_score: 0.45, top_k: 5,
};

const AERO = {
  id: "11111111-1111-4111-8111-111111111111", sku: "AR-1", name: "AeroRun Earbuds", category: "Audio",
  description: "Sport earbuds for running.", features: ["IPX5"], specifications: [{ name: "Weight", value: "6 g" }],
  price: "79.99", currency: "USD", price_updated_at: "2026-12-15T10:00:00Z",
  offers: [{ title: "Winter sale", discount_percent: "10", valid_until: "2027-01-31T23:59:59Z" }],
  stock_status: "in_stock", stock_quantity: 12, stock_updated_at: "2026-12-15T10:00:00Z",
  faqs: [{ question: "Can I swim?", answer: "No." }], limitations: ["No ANC"], related: [], is_active: true,
  created_at: "2026-12-15T10:00:00Z", updated_at: "2026-12-15T10:00:00Z", index: { chunks: 5, embedded: 5, pending: 0 },
};

interface Mock {
  products: object[];
  health?: object;
  onCreate?: (body: Record<string, unknown>) => object;
  onImport?: (r: Route) => Promise<void>;
}

async function mockBackend(page: Page, mock: Mock) {
  await signedIn(page);
  await page.route("**/api/knowledge/health", (r) =>
    r.fulfill({ status: (mock.health as { embedding_reachable?: boolean })?.embedding_reachable === false ? 503 : 200, json: mock.health ?? HEALTH }),
  );
  await page.route("**/api/knowledge/documents", (r) => r.fulfill({ json: { items: [], total: 0 } }));
  await page.route("**/api/products?*", async (r) => {
    if (r.request().method() === "GET") {
      await r.fulfill({ json: { items: mock.products, total: mock.products.length, limit: 200, offset: 0 } });
    }
  });
  await page.route("**/api/products", async (r) => {
    const body = r.request().postDataJSON() as Record<string, unknown>;
    const created = mock.onCreate ? mock.onCreate(body) : { ...AERO, ...body, id: "22222222-2222-4222-8222-222222222222" };
    if ("error" in created) return r.fulfill({ status: 409, json: created });
    mock.products = [...mock.products, created];
    await r.fulfill({ status: 201, json: created });
  });
  await page.route("**/api/products/11111111-1111-4111-8111-111111111111", async (r) => {
    const body = r.request().postDataJSON() as Record<string, unknown>;
    const updated = { ...AERO, ...body };
    mock.products = [updated];
    await r.fulfill({ json: updated });
  });
  if (mock.onImport) await page.route("**/api/products/import", mock.onImport);
}

test("empty catalogue says the agent treats details as unknown", async ({ page }) => {
  await mockBackend(page, { products: [], health: { ...HEALTH, active_products: 0, chunks: 0, embedded_chunks: 0 } });
  await page.goto("/products");
  await expect(page.getByTestId("products-empty")).toContainText("treats every product detail as unknown");
  await expect(page.getByTestId("knowledge-health")).toContainText("bge-m3");
  await expect(page.getByTestId("knowledge-health")).toContainText("0 active products");
});

test("lists products and adds one through the form", async ({ page }) => {
  let sent: Record<string, unknown> = {};
  await mockBackend(page, {
    products: [AERO],
    onCreate: (body) => {
      sent = body;
      return { ...AERO, ...body, id: "22222222-2222-4222-8222-222222222222", offers: body.offers ?? [] };
    },
  });
  await page.goto("/products");
  const row = page.getByTestId("product-row").first();
  await expect(row).toContainText("AeroRun Earbuds");
  await expect(row).toContainText("$79.99");
  await expect(row).toContainText("In stock · 12");

  await page.getByRole("button", { name: "Add product" }).click();
  const form = page.getByTestId("product-form");
  await form.getByLabel("Name *").fill("StudioMax Headphones");
  await form.getByLabel("Price", { exact: true }).fill("199");
  await form.getByLabel("Features").fill("Noise cancelling\n30 hours battery");
  await form.getByLabel("Specifications").fill("Weight: 250 g");
  await form.getByLabel("Stock", { exact: true }).selectOption("out_of_stock");
  await form.getByRole("button", { name: "Add offer" }).click();
  await form.getByLabel("Offer title").fill("Launch offer");
  await form.getByLabel("Discount", { exact: true }).fill("15");
  await form.getByRole("button", { name: "Add product" }).click();

  await expect(page.getByTestId("product-form")).toHaveCount(0);
  await expect(page.getByRole("status")).toContainText("Saved StudioMax Headphones");
  expect(sent).toMatchObject({
    name: "StudioMax Headphones",
    price: "199",
    features: ["Noise cancelling", "30 hours battery"],
    specifications: [{ name: "Weight", value: "250 g" }],
    stock_status: "out_of_stock",
    offers: [{ title: "Launch offer", discount_percent: "15" }],
  });
});

test("form checks formats before sending and shows backend errors", async ({ page }) => {
  await mockBackend(page, {
    products: [AERO],
    onCreate: () => ({ error: { code: "product_exists", message: "A product named 'AeroRun Earbuds' already exists." } }),
  });
  await page.goto("/products");
  await page.getByRole("button", { name: "Add product" }).click();
  const form = page.getByTestId("product-form");
  await form.getByLabel("Name *").fill("AeroRun Earbuds");
  await form.getByLabel("Specifications").fill("no colon here");
  await form.getByRole("button", { name: "Add product" }).click();
  await expect(page.getByTestId("product-form-errors")).toContainText('must look like "Name: value"');
  await form.getByLabel("Specifications").fill("");
  await form.getByRole("button", { name: "Add product" }).click();
  await expect(page.getByTestId("product-form-errors")).toContainText("already exists");
});

test("editing sends the new price", async ({ page }) => {
  await mockBackend(page, { products: [AERO] });
  await page.goto("/products");
  await page.getByRole("button", { name: "Edit" }).click();
  const form = page.getByTestId("product-form");
  await expect(form.getByLabel("Name *")).toHaveValue("AeroRun Earbuds");
  await expect(form.getByTestId("offer-row")).toHaveCount(1);
  await form.getByLabel("Price", { exact: true }).fill("74.99");
  const request = page.waitForRequest((r) => r.method() === "PUT");
  await form.getByRole("button", { name: "Save changes" }).click();
  expect((await request).postDataJSON()).toMatchObject({ price: "74.99", name: "AeroRun Earbuds" });
  await expect(page.getByTestId("product-row").first()).toContainText("$74.99");
});

test("import shows row errors, then a successful result", async ({ page }) => {
  let attempt = 0;
  await mockBackend(page, {
    products: [AERO],
    onImport: async (r) => {
      attempt += 1;
      if (attempt === 1) {
        return r.fulfill({
          status: 422,
          json: {
            error: {
              code: "import_validation_failed",
              message: "2 problem(s) found; nothing was imported.",
              details: { errors: [{ row: 3, field: "price", message: "Input should be greater than or equal to 0" }, { row: 4, field: "name", message: "duplicate of row 1" }] },
            },
          },
        });
      }
      return r.fulfill({
        json: { kind: "products", dry_run: false, created: 2, updated: 1, unchanged: 0, products: [], document: null, chunks: 9, embedded: 9, pending: 0, warnings: ["Ignored unknown columns: colour"] },
      });
    },
  });
  await page.goto("/products");
  await page.getByLabel("Import file").setInputFiles({ name: "catalogue.csv", mimeType: "text/csv", buffer: Buffer.from("name,price\nA,1\n") });
  await expect(page.getByTestId("import-file-name")).toHaveText("catalogue.csv");
  await page.getByRole("button", { name: "Import", exact: true }).click();
  const error = page.getByTestId("import-error");
  await expect(error).toContainText("nothing was imported");
  await expect(error).toContainText("Row 3 · price");
  await expect(error).toContainText("Row 4 · name: duplicate of row 1");
  await page.getByRole("button", { name: "Import", exact: true }).click();
  await expect(page.getByTestId("import-result")).toContainText("2 new, 1 updated, 0 unchanged");
  await expect(page.getByTestId("import-result")).toContainText("Ignored unknown columns");
});

test("a document import can be attached to a product", async ({ page }) => {
  let form = "";
  await mockBackend(page, {
    products: [AERO],
    onImport: async (r) => {
      form = r.request().postData() ?? "";
      await r.fulfill({
        json: {
          kind: "document", dry_run: false, created: 1, updated: 0, unchanged: 0, products: [], chunks: 3, embedded: 3, pending: 0, warnings: [],
          document: { id: "d1", product_id: AERO.id, title: "guide", filename: "guide.pdf", doc_type: "pdf", size_bytes: 10, pages: 2, created_at: "", updated_at: "", index: null },
        },
      });
    },
  });
  await page.goto("/products");
  await page.getByLabel("Import file").setInputFiles({ name: "guide.pdf", mimeType: "application/pdf", buffer: Buffer.from("%PDF-1.4") });
  await page.getByLabel("About product (optional)").selectOption(AERO.id);
  await page.getByRole("button", { name: "Import", exact: true }).click();
  await expect(page.getByTestId("import-result")).toContainText('document "guide", 3 chunks');
  expect(form).toContain(AERO.id);
});

test("knowledge search shows catalogue facts and matching text", async ({ page }) => {
  await mockBackend(page, { products: [AERO] });
  await page.route("**/api/knowledge/search", (r) =>
    r.fulfill({
      json: {
        query: "earbuds for running", mode: "vector", embedding_model: "bge-m3",
        hits: [{ chunk_id: "c1", kind: "overview", text: "AeroRun Earbuds (Audio): Sport earbuds for running.", score: 0.71, vector_score: 0.69, keyword_score: 0.2, product_id: AERO.id, product_name: "AeroRun Earbuds", document_id: null, document_title: null, page: null, source: "product:1#overview" }],
        products: [{ product_id: AERO.id, name: "AeroRun Earbuds", text: "PRODUCT: AeroRun Earbuds\n- Price: $79.99 (confirmed 2026-12-15).", price_quotable: true, stock_current: true, current_offers: 1 }],
        timing_ms: { total_ms: 41 },
      },
    }),
  );
  await page.goto("/products");
  await page.getByLabel("Customer question").fill("earbuds for running");
  await page.getByRole("button", { name: "Search" }).click();
  await expect(page.getByTestId("search-result")).toContainText("Semantic search (bge-m3) · 41 ms");
  await expect(page.getByTestId("search-facts")).toContainText("Price: $79.99");
  await expect(page.getByTestId("search-hit")).toContainText("score 0.71");
});

test("embedding outage is shown and reindex is disabled", async ({ page }) => {
  await mockBackend(page, {
    products: [{ ...AERO, index: { chunks: 5, embedded: 0, pending: 5 } }],
    health: { ...HEALTH, status: "degraded", embedding_reachable: false, embedding_dimensions: null, embedding_error: "Embedding model 'bge-m3' is not installed. Run: ollama pull bge-m3", embedded_chunks: 0, pending_chunks: 5 },
  });
  await page.goto("/products");
  await expect(page.getByTestId("knowledge-health")).toContainText("ollama pull bge-m3");
  await expect(page.getByTestId("pending-chunks")).toContainText("5 waiting for embeddings");
  await expect(page.getByRole("button", { name: "Reindex" })).toBeDisabled();
  if ((page.viewportSize()?.width ?? 0) >= 640) {
    await expect(page.getByTestId("product-row")).toContainText("5 pending");
  }
});

test("a member can read the catalogue but not change it", async ({ page }) => {
  await mockBackend(page, { products: [AERO] });
  await signedIn(page, "member");
  await page.goto("/products");
  await expect(page.getByTestId("product-row")).toHaveCount(1);
  for (const name of ["Add product", "Edit", "Reindex", /^Delete/]) await expect(page.getByRole("button", { name })).toHaveCount(0);
  await expect(page.getByLabel("Import file")).toHaveCount(0);
});

test("the catalogue needs a login", async ({ page }) => {
  await page.route("**/api/auth/me", (r) => r.fulfill({ status: 401, json: { error: { code: "not_signed_in", message: "Please sign in." } } }));
  await page.goto("/products");
  await expect(page.getByRole("button", { name: "Sign in", exact: true }).first()).toBeVisible();
});
