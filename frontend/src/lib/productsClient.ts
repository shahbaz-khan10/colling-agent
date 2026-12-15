import { AIRequestError } from "@/lib/aiClient";
import type {
  ImportResult,
  ImportRowError,
  KnowledgeDocument,
  KnowledgeHealth,
  Product,
  ProductInput,
  ProductList,
  ReindexResult,
  SearchResponse,
} from "@/types/products";

/** An API error that may carry per-row import problems or field errors. */
export class ProductsError extends AIRequestError {
  constructor(
    code: string,
    message: string,
    status: number,
    public rows: ImportRowError[] = [],
  ) {
    super(code, message, status);
  }
}

interface ErrorBody {
  error?: { code: string; message: string; details?: unknown };
}

async function readError(res: Response): Promise<ProductsError> {
  try {
    const body = (await res.json()) as ErrorBody;
    if (body.error) {
      const details = body.error.details as { errors?: unknown } | unknown[] | undefined;
      let rows: ImportRowError[] = [];
      if (details && !Array.isArray(details) && Array.isArray((details as { errors?: unknown }).errors)) {
        rows = (details as { errors: ImportRowError[] }).errors;
      } else if (Array.isArray(details)) {
        // FastAPI validation errors: [{loc: [...], msg}]
        rows = (details as { loc?: unknown[]; msg?: string }[]).map((d) => ({
          row: null,
          field: (d.loc ?? []).filter((p) => p !== "body").join("."),
          message: d.msg ?? "invalid",
        }));
      }
      return new ProductsError(body.error.code, body.error.message, res.status, rows);
    }
  } catch {
    /* not JSON */
  }
  return new ProductsError("http_error", `Request failed (HTTP ${res.status})`, res.status);
}

async function call<T>(url: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(url, { cache: "no-store", ...init });
  } catch {
    throw new ProductsError("network_error", "Could not reach the server.", 0);
  }
  if (!res.ok) throw await readError(res);
  return (res.status === 204 ? undefined : await res.json()) as T;
}

const json = (body: unknown, method = "POST"): RequestInit => ({
  method,
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});

export function listProducts(q = "", limit = 200): Promise<ProductList> {
  const params = new URLSearchParams({ limit: String(limit) });
  if (q.trim()) params.set("q", q.trim());
  return call<ProductList>(`/api/products?${params}`);
}

export const createProduct = (body: ProductInput) => call<Product>("/api/products", json(body));
export const updateProduct = (id: string, body: ProductInput) => call<Product>(`/api/products/${id}`, json(body, "PUT"));
export const deleteProduct = (id: string) => call<void>(`/api/products/${id}`, { method: "DELETE" });

export function importFile(opts: { file: File; productId?: string; dryRun?: boolean }): Promise<ImportResult> {
  const form = new FormData();
  form.append("file", opts.file, opts.file.name);
  if (opts.productId) form.append("product_id", opts.productId);
  form.append("dry_run", String(Boolean(opts.dryRun)));
  return call<ImportResult>("/api/products/import", { method: "POST", body: form });
}

/** Health answers 503 with a full body when embeddings are down; return it either way. */
export async function getKnowledgeHealth(): Promise<KnowledgeHealth> {
  const res = await fetch("/api/knowledge/health", { cache: "no-store" });
  if (res.status === 200 || res.status === 503) return (await res.json()) as KnowledgeHealth;
  throw await readError(res);
}

export const searchKnowledge = (query: string, limit = 5) =>
  call<SearchResponse>("/api/knowledge/search", json({ query, limit }));
export const reindexKnowledge = (force = false) => call<ReindexResult>("/api/knowledge/reindex", json({ force }));
export const listDocuments = () => call<{ items: KnowledgeDocument[]; total: number }>("/api/knowledge/documents");
export const deleteDocument = (id: string) => call<void>(`/api/knowledge/documents/${id}`, { method: "DELETE" });
