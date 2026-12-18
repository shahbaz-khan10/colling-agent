import { type NextRequest } from "next/server";

import { backendInternalUrl } from "@/lib/config";
import { foreign, isForeign, sessionHeader } from "@/lib/session";

export const dynamic = "force-dynamic";
export const maxDuration = 300;

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

function allowed(path: string[], method: string): boolean {
  const key = path.join("/");
  if (key === "health" || key === "documents") return method === "GET";
  if (key === "search" || key === "reindex") return method === "POST";
  return path.length === 2 && path[0] === "documents" && UUID.test(path[1]) && method === "DELETE";
}

/** Server-side proxy: /api/knowledge/<path> → backend /api/v1/knowledge/<path>. */
async function proxy(req: NextRequest, ctx: { params: Promise<{ path: string[] }> }) {
  const path = (await ctx.params).path;
  if (!allowed(path, req.method)) {
    return Response.json({ error: { code: "not_found", message: "Unknown knowledge endpoint" } }, { status: 404 });
  }
  if (isForeign(req)) return foreign();
  const headers: Record<string, string> = { Accept: "application/json", ...sessionHeader(req) };
  const init: RequestInit = { method: req.method, headers, cache: "no-store", signal: req.signal };
  if (req.method === "POST") {
    headers["Content-Type"] = "application/json";
    init.body = await req.text();
  }
  let upstream: Response;
  try {
    upstream = await fetch(`${backendInternalUrl()}/api/v1/knowledge/${path.join("/")}${req.nextUrl.search}`, init);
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

export { proxy as DELETE, proxy as GET, proxy as POST };
