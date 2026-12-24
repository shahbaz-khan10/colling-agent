"use client";

import { useCallback, useEffect, useState } from "react";

import { Card } from "@/components/Card";
import { useSession } from "@/components/crm/SignedIn";
import { Icon } from "@/components/Icon";
import { ImportCard, SearchCard } from "@/components/products/KnowledgePanels";
import { ProductForm } from "@/components/products/ProductForm";
import {
  ProductsError,
  deleteProduct,
  getKnowledgeHealth,
  listDocuments,
  listProducts,
  reindexKnowledge,
} from "@/lib/productsClient";
import { STOCK_LABELS, type KnowledgeDocument, type KnowledgeHealth, type Product } from "@/types/products";

function price(p: Product): string {
  if (p.price == null) return "—";
  const n = Number(p.price);
  const currency = p.currency ?? "USD";
  try {
    return new Intl.NumberFormat(undefined, { style: "currency", currency }).format(n);
  } catch {
    return `${p.price} ${currency}`;
  }
}

const STOCK_STYLE: Record<string, string> = {
  in_stock: "bg-emerald-50 text-emerald-700",
  low_stock: "bg-amber-50 text-amber-700",
  out_of_stock: "bg-red-50 text-red-700",
  preorder: "bg-sky-50 text-sky-700",
  discontinued: "bg-slate-100 text-slate-500",
  not_tracked: "bg-slate-100 text-slate-500",
};

function HealthCard({
  health,
  failed,
  onReindex,
  reindexing,
}: {
  health: KnowledgeHealth | null;
  failed: boolean;
  onReindex?: () => void;
  reindexing: boolean;
}) {
  return (
    <div
      className="flex flex-wrap items-center gap-x-6 gap-y-2 rounded-lg border border-slate-200 bg-surface px-5 py-3 text-sm"
      data-testid="knowledge-health"
    >
      {failed && <span className="text-red-700">Could not read the knowledge status from the backend.</span>}
      {health && (
        <>
          <span className="flex items-center gap-2">
            <span
              className={`h-2 w-2 rounded-full ${health.embedding_reachable ? "bg-emerald-500" : "bg-red-500"}`}
              aria-hidden
            />
            <span className="font-mono text-slate-900">{health.embedding_model}</span>
            <span className="text-slate-500">
              {health.embedding_reachable ? `${health.embedding_dimensions}-dim embeddings` : "embeddings unavailable"}
            </span>
          </span>
          <span className="text-slate-600">
            {health.active_products} active product{health.active_products === 1 ? "" : "s"} · {health.documents} document
            {health.documents === 1 ? "" : "s"} · {health.embedded_chunks}/{health.chunks} chunks indexed
          </span>
          {health.embedding_error && <span className="w-full text-xs text-red-700">{health.embedding_error}</span>}
          {health.pending_chunks > 0 && (
            <span className="text-amber-700" data-testid="pending-chunks">
              {health.pending_chunks} waiting for embeddings
            </span>
          )}
        </>
      )}
      {onReindex && <button
        type="button"
        onClick={onReindex}
        disabled={reindexing || !health?.embedding_reachable}
        className="ml-auto inline-flex items-center gap-1 rounded-md border border-slate-300 px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
      >
        <Icon name="refresh" className={`h-3.5 w-3.5 ${reindexing ? "animate-spin" : ""}`} />
        Reindex
      </button>}
    </div>
  );
}

export function ProductsManager() {
  // Only an owner or admin may change what the agent tells customers; the backend checks it too.
  const { isAdmin } = useSession();
  const [products, setProducts] = useState<Product[] | null>(null);
  const [documents, setDocuments] = useState<KnowledgeDocument[]>([]);
  const [health, setHealth] = useState<KnowledgeHealth | null>(null);
  const [healthFailed, setHealthFailed] = useState(false);
  const [query, setQuery] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [editing, setEditing] = useState<Product | "new" | null>(null);
  const [reindexing, setReindexing] = useState(false);

  const refresh = useCallback(async () => {
    try {
      const [list, docs] = await Promise.all([listProducts(), listDocuments()]);
      setProducts(list.items);
      setDocuments(docs.items);
      setError(null);
    } catch (err) {
      setError(err instanceof ProductsError ? err.message : "Could not load the products.");
      setProducts((p) => p ?? []);
    }
    try {
      setHealth(await getKnowledgeHealth());
      setHealthFailed(false);
    } catch {
      setHealthFailed(true);
    }
  }, []);

  useEffect(() => {
    // Initial load from the backend.
    void refresh();
  }, [refresh]);

  async function remove(p: Product) {
    if (!window.confirm(`Delete "${p.name}"? The agent will no longer know about it.`)) return;
    try {
      await deleteProduct(p.id);
      setNotice(`Deleted ${p.name}.`);
      await refresh();
    } catch (err) {
      setError(err instanceof ProductsError ? err.message : "Could not delete the product.");
    }
  }

  async function reindex() {
    setReindexing(true);
    try {
      const r = await reindexKnowledge();
      setNotice(`Reindexed ${r.chunks} chunk(s) in ${(r.duration_ms / 1000).toFixed(1)} s.`);
      await refresh();
    } catch (err) {
      setError(err instanceof ProductsError ? err.message : "Reindex failed.");
    } finally {
      setReindexing(false);
    }
  }

  const q = query.trim().toLowerCase();
  const shown = (products ?? []).filter(
    (p) => !q || [p.name, p.sku ?? "", p.category ?? ""].some((v) => v.toLowerCase().includes(q)),
  );

  return (
    <div className="space-y-6">
      <HealthCard health={health} failed={healthFailed} onReindex={isAdmin ? reindex : undefined} reindexing={reindexing} />

      <div className="grid gap-6 xl:grid-cols-[minmax(0,1fr)_minmax(0,24rem)]">
        <Card
          title={
            <span className="flex items-center justify-between gap-3">
              <span>Catalogue</span>
              {isAdmin && <button
                type="button"
                onClick={() => setEditing("new")}
                className="inline-flex items-center gap-1 rounded-md bg-indigo-600 px-2.5 py-1 text-xs font-medium text-white hover:bg-indigo-500"
              >
                <Icon name="plus" className="h-3.5 w-3.5" />
                Add product
              </button>}
            </span>
          }
        >
          {error && (
            <p data-testid="products-error" className="mb-3 rounded-md bg-red-50 px-3 py-2 text-sm text-red-700">
              {error}
            </p>
          )}
          {notice && (
            <p className="mb-3 rounded-md bg-emerald-50 px-3 py-2 text-sm text-emerald-800" role="status">
              {notice}
            </p>
          )}
          <input
            className="mb-3 w-full rounded-md border border-slate-300 px-2 py-1.5 text-sm"
            placeholder="Filter by name, SKU or category"
            aria-label="Filter products"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
          {products === null ? (
            <p className="py-8 text-center text-sm text-slate-500">Loading…</p>
          ) : products.length === 0 ? (
            <div className="py-10 text-center text-sm text-slate-500" data-testid="products-empty">
              <p className="font-medium text-slate-700">No products yet.</p>
              <p className="mt-1">
                Add a product or import a JSON/CSV file. Until then the agent treats every product detail as unknown.
              </p>
            </div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-sm" data-testid="products-table">
                <thead className="border-b border-slate-200 text-xs uppercase tracking-wide text-slate-500">
                  <tr>
                    <th className="py-2 pr-3 font-medium">Product</th>
                    <th className="py-2 pr-3 font-medium">Price</th>
                    <th className="py-2 pr-3 font-medium">Stock</th>
                    <th className="hidden py-2 pr-3 font-medium sm:table-cell">Offers</th>
                    <th className="hidden py-2 pr-3 font-medium sm:table-cell">Index</th>
                    <th className="py-2" />
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {shown.map((p) => (
                    <tr key={p.id} data-testid="product-row" className={p.is_active ? "" : "opacity-60"}>
                      <td className="py-2 pr-3">
                        <span className="font-medium text-slate-900">{p.name}</span>
                        <span className="block text-xs text-slate-500">
                          {[p.sku, p.category, p.is_active ? null : "inactive"].filter(Boolean).join(" · ") || "—"}
                        </span>
                      </td>
                      <td className="py-2 pr-3 tabular-nums">{price(p)}</td>
                      <td className="py-2 pr-3">
                        <span className={`whitespace-nowrap rounded px-1.5 py-0.5 text-xs ${STOCK_STYLE[p.stock_status]}`}>
                          {STOCK_LABELS[p.stock_status]}
                          {p.stock_quantity != null && p.stock_status !== "not_tracked" ? ` · ${p.stock_quantity}` : ""}
                        </span>
                      </td>
                      <td className="hidden py-2 pr-3 text-xs text-slate-600 sm:table-cell">{p.offers.length || "—"}</td>
                      <td className="hidden py-2 pr-3 text-xs sm:table-cell">
                        {p.index && p.index.pending > 0 ? (
                          <span className="text-amber-700">{p.index.pending} pending</span>
                        ) : (
                          <span className="text-slate-600">{p.index?.chunks ?? 0} chunks</span>
                        )}
                      </td>
                      <td className="whitespace-nowrap py-2 text-right">
                        {isAdmin && <>
                        <button
                          type="button"
                          onClick={() => setEditing(p)}
                          className="rounded px-2 py-1 text-xs font-medium text-indigo-600 hover:bg-indigo-50"
                        >
                          Edit
                        </button>
                        <button
                          type="button"
                          onClick={() => remove(p)}
                          aria-label={`Delete ${p.name}`}
                          className="rounded p-1 text-slate-400 hover:bg-slate-100 hover:text-red-600"
                        >
                          <Icon name="trash" className="h-4 w-4" />
                        </button>
                        </>}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {shown.length === 0 && <p className="py-6 text-center text-sm text-slate-500">No product matches the filter.</p>}
            </div>
          )}
        </Card>

        <div className="space-y-6">
          {isAdmin && <ImportCard products={products ?? []} documents={documents} onImported={refresh} />}
          <SearchCard disabled={!products?.length && !documents.length} />
        </div>
      </div>

      {editing && (
        <ProductForm
          product={editing === "new" ? null : editing}
          onClose={() => setEditing(null)}
          onSaved={(saved) => {
            setEditing(null);
            setNotice(`Saved ${saved.name}.`);
            void refresh();
          }}
        />
      )}
    </div>
  );
}
