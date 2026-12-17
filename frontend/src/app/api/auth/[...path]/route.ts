import { type NextRequest } from "next/server";

import { forward, problem, sessionCookie } from "@/lib/session";

export const dynamic = "force-dynamic";

/** Server-side proxy for sign-in and users: /api/auth/<path> → backend /api/v1/auth/<path>. */
const ALLOWED = /^(login|logout|me|password|colleagues|users(\/[0-9a-f-]{36})?)$/i;

async function proxy(req: NextRequest, ctx: { params: Promise<{ path: string[] }> }) {
  const path = (await ctx.params).path.join("/");
  if (!ALLOWED.test(path)) return problem(404, "not_found", "Unknown endpoint");
  const res = await forward(req, `auth/${path}`);

  if (path === "login" && res.ok) {
    const body = (await res.json()) as { token: string; expires_at: string; user: unknown };
    // The token goes into the cookie only, never to the page.
    return Response.json(body.user, {
      headers: { "Cache-Control": "no-store", "Set-Cookie": sessionCookie(req, body.token, new Date(body.expires_at)) },
    });
  }
  if (path === "logout" && res.status !== 403) {
    return new Response(null, { status: 204, headers: { "Set-Cookie": sessionCookie(req, "", new Date(0)) } });
  }
  return res;
}

export { proxy as GET, proxy as PATCH, proxy as POST };
