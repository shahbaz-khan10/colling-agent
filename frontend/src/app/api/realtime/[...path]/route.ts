import { type NextRequest } from "next/server";

import { backendInternalUrl, backendPublicUrl } from "@/lib/config";
import { forward, sessionHeader } from "@/lib/session";

export const dynamic = "force-dynamic";

/**
 * /api/realtime/config → where the browser opens the voice WebSocket, with a ticket for one connection.
 * Next.js route handlers cannot proxy WebSockets, so the browser connects to
 * the backend directly; the backend checks the page's Origin (CORS_ORIGINS).
 * /api/realtime/health, /api/realtime/events → backend /api/v1/realtime/*.
 */
async function handler(req: NextRequest, ctx: { params: Promise<{ path: string[] }> }) {
  const path = (await ctx.params).path.join("/");
  if (path === "config") {
    const answer = await forward(req, "realtime/ticket", "POST");
    if (!answer.ok) return answer;
    const { ticket } = (await answer.json()) as { ticket: string };
    const url = new URL("/api/v1/realtime/ws", backendPublicUrl());
    url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
    return Response.json({ websocket_url: url.toString(), ticket }, { headers: { "Cache-Control": "no-store" } });
  }
  if (path !== "health" && path !== "events") {
    return Response.json({ error: { code: "not_found", message: "Unknown endpoint" } }, { status: 404 });
  }
  let upstream: Response;
  try {
    upstream = await fetch(`${backendInternalUrl()}/api/v1/realtime/${path}${req.nextUrl.search}`, {
      headers: { Accept: "application/json", ...sessionHeader(req) },
      cache: "no-store",
      signal: req.signal,
    });
  } catch {
    return Response.json(
      { error: { code: "backend_unreachable", message: "The backend API is unreachable." } },
      { status: 502 },
    );
  }
  return new Response(upstream.body, {
    status: upstream.status,
    headers: { "Content-Type": upstream.headers.get("content-type") || "application/json", "Cache-Control": "no-store" },
  });
}

export { handler as GET };
