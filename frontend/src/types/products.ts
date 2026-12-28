export type StockStatus = "in_stock" | "low_stock" | "out_of_stock" | "preorder" | "discontinued" | "not_tracked";

export const STOCK_LABELS: Record<StockStatus, string> = {
  in_stock: "In stock",
  low_stock: "Low stock",
  out_of_stock: "Out of stock",
  preorder: "Pre-order",
  discontinued: "Discontinued",
  not_tracked: "Not tracked",
};

export interface Specification {
  name: string;
  value: string;
}

export interface FAQ {
  question: string;
  answer: string;
}

export interface Offer {
  title: string;
  description?: string | null;
  discount_percent?: string | number | null;
  discount_amount?: string | number | null;
  valid_from?: string | null;
  valid_until?: string | null;
}

export interface IndexStatus {
  chunks: number;
  embedded: number;
  pending: number;
}

export interface Product {
  id: string;
  sku: string | null;
  name: string;
  category: string | null;
  description: string | null;
  features: string[];
  specifications: Specification[];
  price: string | null;
  currency: string | null;
  price_updated_at: string | null;
  offers: Offer[];
  stock_status: StockStatus;
  stock_quantity: number | null;
  stock_updated_at: string | null;
  faqs: FAQ[];
  limitations: string[];
  related: string[];
  benefits?: string[];
  target_audience?: string[];
  terms?: string[];
  is_active: boolean;
  created_at: string;
  updated_at: string;
  index: IndexStatus | null;
}

/** Body for create (all of it) or update (only the fields sent change). */
export type ProductInput = Partial<Omit<Product, "id" | "created_at" | "updated_at" | "index">>;

export interface ProductList {
  items: Product[];
  total: number;
  limit: number;
  offset: number;
}

export interface KnowledgeDocument {
  id: string;
  product_id: string | null;
  title: string;
  filename: string;
  doc_type: "pdf" | "docx" | "text";
  size_bytes: number;
  pages: number | null;
  created_at: string;
  updated_at: string;
  index: IndexStatus | null;
}

export interface ImportRowError {
  row: number | null;
  field: string | null;
  message: string;
}

export interface ImportResult {
  kind: "products" | "document";
  dry_run: boolean;
  created: number;
  updated: number;
  unchanged: number;
  products: string[];
  document: KnowledgeDocument | null;
  chunks: number;
  embedded: number;
  pending: number;
  warnings: string[];
}

export interface SearchHit {
  chunk_id: string;
  kind: string;
  text: string;
  score: number;
  vector_score: number | null;
  keyword_score: number;
  product_id: string | null;
  product_name: string | null;
  document_id: string | null;
  document_title: string | null;
  page: number | null;
  source: string;
}

export interface ProductFacts {
  product_id: string;
  name: string;
  text: string;
  price_quotable: boolean;
  stock_current: boolean;
  current_offers: number;
}

export interface SearchResponse {
  query: string;
  mode: "vector" | "keyword";
  embedding_model: string | null;
  hits: SearchHit[];
  products: ProductFacts[];
  timing_ms: Record<string, number>;
}

export interface KnowledgeHealth {
  status: "ok" | "degraded" | "disabled";
  enabled: boolean;
  embedding_model: string;
  embedding_reachable: boolean;
  embedding_dimensions: number | null;
  embedding_error: string | null;
  vector_store: string;
  products: number;
  active_products: number;
  documents: number;
  chunks: number;
  embedded_chunks: number;
  pending_chunks: number;
  other_model_chunks: number;
  min_score: number;
  top_k: number;
}

export interface ReindexResult {
  products: number;
  documents: number;
  chunks: number;
  embedded: number;
  pending: number;
  duration_ms: number;
}
