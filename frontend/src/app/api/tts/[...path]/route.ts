import { type NextRequest } from "next/server";

import { backendInternalUrl } from "@/lib/config";
import { foreign, isForeign, sessionHeader } from "@/lib/session";

export const dynamic = "force-dynamic";
// Speech generation on CPU can take a minute for long text.
export const maxDuration = 300;

/** Server-side proxy: /api/tts/<path> → backend /api/v1/tts/<path>. */
const ALLOWED: Record<string, string[]> = {
  health: ["GET"],
  voices: ["GET"],
  synthesize: ["POST"],
  chat: ["POST"],
};

async function proxy(req: NextRequest, ctx: { params: Promise<{ path: string[] }> }) {
  const path = (await ctx.params).path.join("/");
  if (!ALLOWED[path]?.includes(req.method)) {
    return Response.json({ error: { code: "not_found", message: "Unknown speech endpoint" } }, { status: 404 });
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
    upstream = await fetch(`${backendInternalUrl()}/api/v1/tts/${path}`, init);
  } catch {
    return Response.json(
      { error: { code: "backend_unreachable", message: "The backend API is unreachable." } },
      { status: 502 },
    );
  }
  const out = new Headers({ "Cache-Control": "no-store" });
  const type = upstream.headers.get("content-type");
  if (type) out.set("Content-Type", type);
  return new Response(upstream.body, { status: upstream.status, headers: out });
}

export { proxy as GET, proxy as POST };
