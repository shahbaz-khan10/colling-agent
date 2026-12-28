"use client";

import { useState } from "react";

import { Icon } from "@/components/Icon";
import { ProductsError, createProduct, updateProduct } from "@/lib/productsClient";
import { STOCK_LABELS, type Offer, type Product, type ProductInput, type StockStatus } from "@/types/products";

const lines = (text: string) =>
  text
    .split("\n")
    .map((l) => l.trim())
    .filter(Boolean);

interface OfferRow {
  title: string;
  kind: "percent" | "amount";
  value: string;
  validUntil: string;
}

function toRows(offers: Offer[]): OfferRow[] {
  return offers.map((o) => ({
    title: o.title,
    kind: o.discount_amount != null ? "amount" : "percent",
    value: String(o.discount_amount ?? o.discount_percent ?? ""),
    validUntil: o.valid_until ? o.valid_until.slice(0, 10) : "",
  }));
}

interface Draft {
  name: string;
  sku: string;
  category: string;
  description: string;
  features: string;
  specifications: string;
  price: string;
  currency: string;
  stock_status: StockStatus;
  stock_quantity: string;
  faqs: string;
  limitations: string;
  related: string;
  benefits: string;
  target_audience: string;
  terms: string;
  is_active: boolean;
  offers: OfferRow[];
}

function toDraft(p: Product | null): Draft {
  return {
    name: p?.name ?? "",
    sku: p?.sku ?? "",
    category: p?.category ?? "",
    description: p?.description ?? "",
    features: (p?.features ?? []).join("\n"),
    specifications: (p?.specifications ?? []).map((s) => `${s.name}: ${s.value}`).join("\n"),
    price: p?.price ?? "",
    currency: p?.currency ?? "",
    stock_status: p?.stock_status ?? "not_tracked",
    stock_quantity: p?.stock_quantity != null ? String(p.stock_quantity) : "",
    faqs: (p?.faqs ?? []).map((f) => `${f.question} => ${f.answer}`).join("\n"),
    limitations: (p?.limitations ?? []).join("\n"),
    benefits: (p?.benefits ?? []).join("\n"),
    target_audience: (p?.target_audience ?? []).join("\n"),
    terms: (p?.terms ?? []).join("\n"),
    related: (p?.related ?? []).join(", "),
    is_active: p?.is_active ?? true,
    offers: toRows(p?.offers ?? []),
  };
}

/** Returns the request body, or a list of problems found before sending. */
function toInput(d: Draft): { body: ProductInput; problems: string[] } {
  const problems: string[] = [];
  const specifications = lines(d.specifications).map((l) => {
    const i = l.indexOf(":");
    if (i < 1) problems.push(`Specification "${l}" must look like "Name: value".`);
    return { name: l.slice(0, i).trim(), value: l.slice(i + 1).trim() };
  });
  const faqs = lines(d.faqs).map((l) => {
    const i = l.indexOf("=>");
    if (i < 1) problems.push(`FAQ "${l}" must look like "Question? => Answer".`);
    return { question: l.slice(0, i).trim(), answer: l.slice(i + 2).trim() };
  });
  const offers: Offer[] = d.offers
    .filter((o) => o.title.trim() || o.value.trim())
    .map((o) => ({
      title: o.title.trim(),
      ...(o.value.trim() ? (o.kind === "percent" ? { discount_percent: o.value.trim() } : { discount_amount: o.value.trim() }) : {}),
      valid_until: o.validUntil ? `${o.validUntil}T23:59:59Z` : null,
    }));
  const body: ProductInput = {
    name: d.name.trim(),
    sku: d.sku.trim() || null,
    category: d.category.trim() || null,
    description: d.description.trim() || null,
    features: lines(d.features),
    specifications,
    price: d.price.trim() || null,
    currency: d.currency.trim() || null,
    stock_status: d.stock_status,
    stock_quantity: d.stock_quantity.trim() ? Number(d.stock_quantity) : null,
    faqs,
    limitations: lines(d.limitations),
    benefits: lines(d.benefits),
    target_audience: lines(d.target_audience),
    terms: lines(d.terms),
    related: d.related
      .split(",")
      .map((r) => r.trim())
      .filter(Boolean),
    is_active: d.is_active,
    offers,
  };
  if (!body.name) problems.push("Name is required.");
  return { body, problems };
}

const input = "w-full rounded-md border border-slate-300 bg-surface px-2 py-1.5 text-sm";
const label = "mb-1 block text-sm font-medium text-slate-700";
const hint = "mt-1 text-xs text-slate-500";

export function ProductForm({
  product,
  onClose,
  onSaved,
}: {
  product: Product | null;
  onClose: () => void;
  onSaved: (p: Product) => void;
}) {
  const [draft, setDraft] = useState<Draft>(() => toDraft(product));
  const [busy, setBusy] = useState(false);
  const [errors, setErrors] = useState<string[]>([]);
  const set = <K extends keyof Draft>(key: K, value: Draft[K]) => setDraft((d) => ({ ...d, [key]: value }));
  const setOffer = (i: number, patch: Partial<OfferRow>) =>
    setDraft((d) => ({ ...d, offers: d.offers.map((o, j) => (j === i ? { ...o, ...patch } : o)) }));

  async function save(e: React.FormEvent) {
    e.preventDefault();
    const { body, problems } = toInput(draft);
    if (problems.length) {
      setErrors(problems);
      return;
    }
    setBusy(true);
    setErrors([]);
    try {
      const saved = product ? await updateProduct(product.id, body) : await createProduct(body);
      onSaved(saved);
    } catch (err) {
      if (err instanceof ProductsError) {
        setErrors(err.rows.length ? err.rows.map((r) => `${r.field ? `${r.field}: ` : ""}${r.message}`) : [err.message]);
      } else {
        setErrors(["Something went wrong. Please try again."]);
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="fixed inset-0 z-40 flex items-start justify-center overflow-y-auto bg-slate-950/30 p-4 sm:p-8">
      <form
        onSubmit={save}
        role="dialog"
        aria-modal="true"
        aria-label={product ? `Edit ${product.name}` : "Add product"}
        data-testid="product-form"
        className="w-full max-w-3xl rounded-lg bg-surface shadow-xl"
      >
        <div className="flex items-center justify-between border-b border-slate-200 px-5 py-3">
          <h2 className="text-sm font-semibold text-slate-900">{product ? `Edit ${product.name}` : "Add product"}</h2>
          <button type="button" onClick={onClose} aria-label="Close" className="rounded p-1 text-slate-400 hover:bg-slate-100">
            <Icon name="close" className="h-4 w-4" />
          </button>
        </div>

        <div className="grid gap-4 p-5 sm:grid-cols-2">
          <label className="sm:col-span-2">
            <span className={label}>Name *</span>
            <input className={input} value={draft.name} onChange={(e) => set("name", e.target.value)} maxLength={200} />
          </label>
          <label>
            <span className={label}>SKU</span>
            <input className={input} value={draft.sku} onChange={(e) => set("sku", e.target.value)} maxLength={64} />
          </label>
          <label>
            <span className={label}>Category</span>
            <input className={input} value={draft.category} onChange={(e) => set("category", e.target.value)} maxLength={100} />
          </label>
          <label className="sm:col-span-2">
            <span className={label}>Description</span>
            <textarea className={input} rows={3} value={draft.description} onChange={(e) => set("description", e.target.value)} />
          </label>
          <label>
            <span className={label}>Features</span>
            <textarea className={input} rows={4} value={draft.features} onChange={(e) => set("features", e.target.value)} />
            <span className={hint}>One per line.</span>
          </label>
          <label>
            <span className={label}>Specifications</span>
            <textarea
              className={input}
              rows={4}
              value={draft.specifications}
              onChange={(e) => set("specifications", e.target.value)}
              placeholder="Battery: 8 hours"
            />
            <span className={hint}>One per line, as &quot;Name: value&quot;.</span>
          </label>

          <fieldset className="grid gap-4 rounded-md border border-slate-200 p-3 sm:col-span-2 sm:grid-cols-4">
            <legend className="px-1 text-xs font-semibold uppercase tracking-wide text-slate-500">Price and stock</legend>
            <label>
              <span className={label}>Price</span>
              <input className={input} inputMode="decimal" value={draft.price} onChange={(e) => set("price", e.target.value)} />
            </label>
            <label>
              <span className={label}>Currency</span>
              <input
                className={input}
                value={draft.currency}
                onChange={(e) => set("currency", e.target.value.toUpperCase())}
                maxLength={3}
                placeholder="USD"
              />
            </label>
            <label>
              <span className={label}>Stock</span>
              <select
                className={input}
                aria-label="Stock"
                value={draft.stock_status}
                onChange={(e) => set("stock_status", e.target.value as StockStatus)}
              >
                {Object.entries(STOCK_LABELS).map(([value, text]) => (
                  <option key={value} value={value}>
                    {text}
                  </option>
                ))}
              </select>
            </label>
            <label>
              <span className={label}>Quantity</span>
              <input
                className={input}
                inputMode="numeric"
                value={draft.stock_quantity}
                onChange={(e) => set("stock_quantity", e.target.value)}
              />
            </label>
            <p className={`${hint} sm:col-span-4`}>
              Saving a changed price or stock records it as confirmed today. The agent will not quote prices or stock
              that are older than the configured limit.
            </p>
          </fieldset>

          <fieldset className="space-y-2 rounded-md border border-slate-200 p-3 sm:col-span-2">
            <legend className="px-1 text-xs font-semibold uppercase tracking-wide text-slate-500">Offers</legend>
            {draft.offers.length === 0 && <p className="text-xs text-slate-500">No offers. The agent will not offer discounts.</p>}
            {draft.offers.map((o, i) => (
              <div key={i} className="grid gap-2 sm:grid-cols-[1fr_7rem_6rem_9rem_auto]" data-testid="offer-row">
                <input
                  className={input}
                  aria-label="Offer title"
                  placeholder="Winter sale"
                  value={o.title}
                  onChange={(e) => setOffer(i, { title: e.target.value })}
                />
                <select
                  className={input}
                  aria-label="Discount type"
                  value={o.kind}
                  onChange={(e) => setOffer(i, { kind: e.target.value as OfferRow["kind"] })}
                >
                  <option value="percent">% off</option>
                  <option value="amount">Amount off</option>
                </select>
                <input
                  className={input}
                  aria-label="Discount"
                  inputMode="decimal"
                  value={o.value}
                  onChange={(e) => setOffer(i, { value: e.target.value })}
                />
                <input
                  className={input}
                  aria-label="Valid until"
                  type="date"
                  value={o.validUntil}
                  onChange={(e) => setOffer(i, { validUntil: e.target.value })}
                />
                <button
                  type="button"
                  aria-label="Remove offer"
                  onClick={() => set("offers", draft.offers.filter((_, j) => j !== i))}
                  className="rounded p-1.5 text-slate-400 hover:bg-slate-100 hover:text-red-600"
                >
                  <Icon name="trash" className="h-4 w-4" />
                </button>
              </div>
            ))}
            <button
              type="button"
              onClick={() => set("offers", [...draft.offers, { title: "", kind: "percent", value: "", validUntil: "" }])}
              className="inline-flex items-center gap-1 text-sm font-medium text-indigo-600 hover:text-indigo-500"
            >
              <Icon name="plus" className="h-4 w-4" /> Add offer
            </button>
          </fieldset>

          <label className="sm:col-span-2">
            <span className={label}>FAQs</span>
            <textarea
              className={input}
              rows={3}
              value={draft.faqs}
              onChange={(e) => set("faqs", e.target.value)}
              placeholder="Can I swim with them? => No, they are sweat resistant only."
            />
            <span className={hint}>One per line, as &quot;Question? =&gt; Answer&quot;.</span>
          </label>
          <label>
            <span className={label}>Benefits for the customer</span>
            <textarea className={input} rows={3} value={draft.benefits} onChange={(e) => set("benefits", e.target.value)}
              placeholder="Saves fuel on daily city drives" />
            <span className={hint}>What it does for the customer. One per line.</span>
          </label>
          <label>
            <span className={label}>Target audience</span>
            <textarea className={input} rows={3} value={draft.target_audience} onChange={(e) => set("target_audience", e.target.value)}
              placeholder="Small families; first-time buyers" />
            <span className={hint}>Who it is meant for. One per line.</span>
          </label>
          <label className="sm:col-span-2">
            <span className={label}>Terms and conditions</span>
            <textarea className={input} rows={2} value={draft.terms} onChange={(e) => set("terms", e.target.value)}
              placeholder="1 year warranty; billed monthly per user" />
            <span className={hint}>Conditions the agent may state exactly as written. One per line.</span>
          </label>
          <label>
            <span className={label}>Limitations</span>
            <textarea className={input} rows={3} value={draft.limitations} onChange={(e) => set("limitations", e.target.value)} />
            <span className={hint}>One per line.</span>
          </label>
          <label>
            <span className={label}>Related products</span>
            <input className={input} value={draft.related} onChange={(e) => set("related", e.target.value)} />
            <span className={hint}>Names or SKUs, separated by commas.</span>
            <span className="mt-3 flex items-center gap-2 text-sm text-slate-700">
              <input type="checkbox" checked={draft.is_active} onChange={(e) => set("is_active", e.target.checked)} />
              Active (the agent may talk about it)
            </span>
          </label>
        </div>

        {errors.length > 0 && (
          <ul data-testid="product-form-errors" className="mx-5 mb-4 list-disc rounded-md border border-red-200 bg-red-50 py-2 pl-8 pr-3 text-sm text-red-700">
            {errors.map((e) => (
              <li key={e}>{e}</li>
            ))}
          </ul>
        )}

        <div className="flex justify-end gap-2 border-t border-slate-200 px-5 py-3">
          <button type="button" onClick={onClose} className="rounded-md border border-slate-300 px-3 py-2 text-sm text-slate-700 hover:bg-slate-50">
            Cancel
          </button>
          <button
            type="submit"
            disabled={busy}
            className="inline-flex items-center gap-2 rounded-md bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-500 disabled:opacity-50"
          >
            {busy && <span className="h-4 w-4 animate-spin rounded-full border-2 border-white/40 border-t-white" />}
            {product ? "Save changes" : "Add product"}
          </button>
        </div>
      </form>
    </div>
  );
}
