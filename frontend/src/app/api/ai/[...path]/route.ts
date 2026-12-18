import { type NextRequest } from "next/server";

import { backendInternalUrl } from "@/lib/config";
import { foreign, isForeign, sessionHeader } from "@/lib/session";

export const dynamic = "force-dynamic";

/**
 * Server-side proxy: /api/ai/<path> → backend /api/v1/ai/<path>.
 * Keeps the backend URL out of the browser bundle and passes streamed
 * (text/event-stream) replies straight through.
 */
const ALLOWED = /^(chat|models|health|conversations(\/[0-9a-f-]{36}(\/(messages|reset))?)?)$/i;

async function proxy(req: NextRequest, ctx: { params: Promise<{ path: string[] }> }) {
  const path = (await ctx.params).path.join("/");
  if (!ALLOWED.test(path)) {
    return Response.json({ error: { code: "not_found", message: "Unknown AI endpoint" } }, { status: 404 });
  }

  const target = `${backendInternalUrl()}/api/v1/ai/${path}${req.nextUrl.search}`;
  if (isForeign(req)) return foreign();
  const headers: Record<string, string> = { Accept: req.headers.get("accept") ?? "application/json", ...sessionHeader(req) };
  const init: RequestInit = { method: req.method, headers, cache: "no-store", signal: req.signal };
  if (req.method !== "GET" && req.method !== "DELETE") {
    headers["Content-Type"] = "application/json";
    init.body = await req.text();
  }

  let upstream: Response;
  try {
    upstream = await fetch(target, init);
  } catch {
    return Response.json(
      { error: { code: "backend_unreachable", message: "The backend API is unreachable." } },
      { status: 502 },
    );
  }

  const out = new Headers({ "Cache-Control": "no-store" });
  const type = upstream.headers.get("content-type");
  if (type) out.set("Content-Type", type);
  if (type?.startsWith("text/event-stream")) out.set("X-Accel-Buffering", "no");
  return new Response(upstream.status === 204 ? null : upstream.body, { status: upstream.status, headers: out });
}

export { proxy as DELETE, proxy as GET, proxy as POST };
