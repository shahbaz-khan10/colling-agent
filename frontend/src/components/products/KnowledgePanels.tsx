"use client";

import { useState } from "react";

import { Card } from "@/components/Card";
import { Icon } from "@/components/Icon";
import { ProductsError, deleteDocument, importFile, searchKnowledge } from "@/lib/productsClient";
import type { ImportResult, ImportRowError, KnowledgeDocument, Product, SearchResponse } from "@/types/products";

const input = "w-full rounded-md border border-slate-300 bg-surface px-2 py-1.5 text-sm";

export function ImportCard({
  products,
  documents,
  onImported,
}: {
  products: Product[];
  documents: KnowledgeDocument[];
  onImported: () => void;
}) {
  const [file, setFile] = useState<File | null>(null);
  const [productId, setProductId] = useState("");
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<ImportResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [rows, setRows] = useState<ImportRowError[]>([]);
  const isDocument = Boolean(file && /\.(pdf|docx|txt|md|markdown)$/i.test(file.name));

  async function run(dryRun: boolean) {
    if (!file) return;
    setBusy(true);
    setError(null);
    setRows([]);
    setResult(null);
    try {
      const r = await importFile({ file, productId: isDocument ? productId || undefined : undefined, dryRun });
      setResult(r);
      if (!dryRun) onImported();
    } catch (err) {
      setError(err instanceof ProductsError ? err.message : "The import failed.");
      if (err instanceof ProductsError) setRows(err.rows);
    } finally {
      setBusy(false);
    }
  }

  async function remove(doc: KnowledgeDocument) {
    if (!window.confirm(`Delete the document "${doc.title}"?`)) return;
    try {
      await deleteDocument(doc.id);
      onImported();
    } catch (err) {
      setError(err instanceof ProductsError ? err.message : "Could not delete the document.");
    }
  }

  return (
    <Card title="Import">
      <div className="space-y-3">
        <p className="text-xs leading-5 text-slate-500">
          <strong className="font-medium text-slate-700">JSON or CSV</strong>: products (matched by SKU, then name; existing
          ones are updated). <strong className="font-medium text-slate-700">PDF, DOCX, TXT, MD</strong>: a document the agent
          can search, such as a manual or FAQ. Prices inside documents are never quoted.
        </p>
        <label className="flex cursor-pointer flex-col items-center gap-1 rounded-lg border border-dashed border-slate-300 px-3 py-4 text-center hover:border-indigo-400 hover:bg-indigo-50/40">
          <Icon name="upload" className="h-5 w-5 text-slate-400" />
          <span className="break-all text-sm text-slate-700" data-testid="import-file-name">
            {file ? file.name : "Choose a file"}
          </span>
          <input
            type="file"
            className="sr-only"
            aria-label="Import file"
            accept=".json,.csv,.pdf,.docx,.txt,.md"
            onChange={(e) => {
              setFile(e.target.files?.[0] ?? null);
              setResult(null);
              setError(null);
              setRows([]);
            }}
          />
        </label>
        {isDocument && (
          <label className="block text-sm">
            <span className="mb-1 block font-medium text-slate-700">About product (optional)</span>
            <select className={input} value={productId} onChange={(e) => setProductId(e.target.value)}>
              <option value="">General (no product)</option>
              {products.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
          </label>
        )}
        <div className="flex gap-2">
          <button
            type="button"
            disabled={!file || busy}
            onClick={() => run(true)}
            className="flex-1 rounded-md border border-slate-300 px-3 py-2 text-sm text-slate-700 hover:bg-slate-50 disabled:opacity-50"
          >
            Check only
          </button>
          <button
            type="button"
            disabled={!file || busy}
            onClick={() => run(false)}
            className="inline-flex flex-1 items-center justify-center gap-2 rounded-md bg-indigo-600 px-3 py-2 text-sm font-medium text-white hover:bg-indigo-500 disabled:opacity-50"
          >
            {busy && <span className="h-4 w-4 animate-spin rounded-full border-2 border-white/40 border-t-white" />}
            Import
          </button>
        </div>

        {error && (
          <div data-testid="import-error" className="rounded-md border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700">
            <p>{error}</p>
            {rows.length > 0 && (
              <ul className="mt-1 max-h-40 list-disc overflow-y-auto pl-5 text-xs">
                {rows.map((r, i) => (
                  <li key={i}>
                    {r.row != null && `Row ${r.row}`}
                    {r.field && ` · ${r.field}`}: {r.message}
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}
        {result && (
          <div data-testid="import-result" className="rounded-md border border-emerald-200 bg-emerald-50 px-3 py-2 text-sm text-emerald-800">
            {result.dry_run ? "Check passed (nothing saved): " : "Imported: "}
            {result.kind === "document"
              ? result.unchanged
                ? "this document was already imported."
                : `document "${result.document?.title ?? file?.name}", ${result.chunks} chunks`
              : `${result.created} new, ${result.updated} updated, ${result.unchanged} unchanged`}
            {!result.dry_run && result.pending > 0 && (
              <span className="block text-amber-700">{result.pending} chunk(s) wait for embeddings: run reindex.</span>
            )}
            {result.warnings.map((w) => (
              <span key={w} className="block text-xs text-amber-700">
                {w}
              </span>
            ))}
          </div>
        )}

        <div>
          <h3 className="mb-1 text-xs font-semibold uppercase tracking-wide text-slate-500">Documents</h3>
          {documents.length === 0 ? (
            <p className="text-xs text-slate-500">No documents imported.</p>
          ) : (
            <ul className="divide-y divide-slate-100 text-sm" data-testid="document-list">
              {documents.map((d) => (
                <li key={d.id} className="flex items-center gap-2 py-1.5">
                  <span className="min-w-0 flex-1 truncate" title={d.filename}>
                    {d.title}
                    <span className="ml-1 text-xs text-slate-500">
                      {d.doc_type.toUpperCase()}
                      {d.pages ? ` · ${d.pages} p.` : ""}
                      {d.product_id ? ` · ${products.find((p) => p.id === d.product_id)?.name ?? "product"}` : ""}
                    </span>
                  </span>
                  <button
                    type="button"
                    onClick={() => remove(d)}
                    aria-label={`Delete document ${d.title}`}
                    className="rounded p-1 text-slate-400 hover:bg-slate-100 hover:text-red-600"
                  >
                    <Icon name="trash" className="h-4 w-4" />
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </Card>
  );
}

export function SearchCard({ disabled }: { disabled: boolean }) {
  const [query, setQuery] = useState("");
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<SearchResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function run(e: React.FormEvent) {
    e.preventDefault();
    if (!query.trim()) return;
    setBusy(true);
    setError(null);
    try {
      setResult(await searchKnowledge(query.trim()));
    } catch (err) {
      setError(err instanceof ProductsError ? err.message : "The search failed.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card title="Test a customer question">
      <form onSubmit={run} className="flex gap-2">
        <input
          className={input}
          aria-label="Customer question"
          placeholder="Which earbuds are good for running?"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          maxLength={1000}
        />
        <button
          type="submit"
          disabled={busy || disabled || !query.trim()}
          className="rounded-md bg-indigo-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-indigo-500 disabled:opacity-50"
        >
          Search
        </button>
      </form>
      <p className="mt-2 text-xs text-slate-500">
        Shows what the agent would be given: the catalogue facts and the matching text. Ask the agent itself in the AI
        Playground or Live Conversation.
      </p>
      {error && <p className="mt-3 text-sm text-red-700">{error}</p>}
      {result && (
        <div className="mt-4 space-y-4" data-testid="search-result">
          <p className="text-xs text-slate-500">
            {result.mode === "vector" ? `Semantic search (${result.embedding_model})` : "Keyword search (embeddings unavailable)"}
            {` · ${Math.round(result.timing_ms.total_ms ?? 0)} ms`}
          </p>
          {result.products.length === 0 && result.hits.length === 0 ? (
            <p className="text-sm text-slate-600" data-testid="search-empty">
              Nothing in the catalogue matches. The agent will say it doesn&apos;t have that information.
            </p>
          ) : (
            <>
              {result.products.map((p) => (
                <div key={p.product_id}>
                  <h3 className="mb-1 text-xs font-semibold uppercase tracking-wide text-slate-500">Catalogue facts</h3>
                  <pre className="whitespace-pre-wrap rounded-md bg-slate-50 p-3 text-xs leading-5 text-slate-800" data-testid="search-facts">
                    {p.text}
                  </pre>
                </div>
              ))}
              {result.hits.length > 0 && (
                <div>
                  <h3 className="mb-1 text-xs font-semibold uppercase tracking-wide text-slate-500">Matching text</h3>
                  <ul className="space-y-2 text-sm">
                    {result.hits.map((h) => (
                      <li key={h.chunk_id} className="rounded-md border border-slate-200 p-2" data-testid="search-hit">
                        <p className="text-slate-800">{h.text}</p>
                        <p className="mt-1 text-xs text-slate-500">
                          {h.document_title ? `${h.document_title}${h.page ? `, page ${h.page}` : ""}` : (h.product_name ?? "")} ·{" "}
                          {h.kind} · score {h.score.toFixed(2)}
                        </p>
                      </li>
                    ))}
                  </ul>
                </div>
              )}
            </>
          )}
        </div>
      )}
    </Card>
  );
}
