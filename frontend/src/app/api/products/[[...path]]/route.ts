import { type NextRequest } from "next/server";

import { backendInternalUrl } from "@/lib/config";
import { foreign, isForeign, sessionHeader } from "@/lib/session";

export const dynamic = "force-dynamic";
// Importing a large catalogue embeds every chunk; allow time for it.
export const maxDuration = 300;

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

function allowed(path: string[], method: string): boolean {
  if (path.length === 0) return method === "GET" || method === "POST";
  if (path.length === 1 && path[0] === "import") return method === "POST";
  if (path.length === 1 && UUID.test(path[0])) return ["GET", "PUT", "DELETE"].includes(method);
  return false;
}

/**
 * Server-side proxy: /api/products[/<path>] → backend /api/v1/products[/<path>].
 * Bodies (JSON or a multipart import) are streamed through unchanged; the
 * backend validates everything and enforces the import size limit.
 */
async function proxy(req: NextRequest, ctx: { params: Promise<{ path?: string[] }> }) {
  const path = (await ctx.params).path ?? [];
  if (!allowed(path, req.method)) {
    return Response.json({ error: { code: "not_found", message: "Unknown products endpoint" } }, { status: 404 });
  }
  if (isForeign(req)) return foreign();
  const headers: Record<string, string> = { Accept: "application/json", ...sessionHeader(req) };
  const init: RequestInit & { duplex?: "half" } = { method: req.method, headers, cache: "no-store", signal: req.signal };
  if (req.method === "POST" || req.method === "PUT") {
    const type = req.headers.get("content-type");
    const length = req.headers.get("content-length");
    if (type) headers["Content-Type"] = type;
    if (length) headers["Content-Length"] = length;
    init.body = req.body;
    init.duplex = "half";
  }
  const suffix = path.length ? `/${path.join("/")}` : "";
  let upstream: Response;
  try {
    upstream = await fetch(`${backendInternalUrl()}/api/v1/products${suffix}${req.nextUrl.search}`, init);
  } catch {
    return Response.json(
      { error: { code: "backend_unreachable", message: "The backend API is unreachable." } },
      { status: 502 },
    );
  }
  const out = new Headers({ "Cache-Control": "no-store" });
  const type = upstream.headers.get("content-type");
  if (type) out.set("Content-Type", type);
  return new Response(upstream.status === 204 ? null : upstream.body, { status: upstream.status, headers: out });
}

export { proxy as DELETE, proxy as GET, proxy as POST, proxy as PUT };
