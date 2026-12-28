import { type NextRequest } from "next/server";

import { forward, problem } from "@/lib/session";

export const dynamic = "force-dynamic";

/** Server-side proxy: /api/campaigns[/<path>] → backend /api/v1/campaigns[/<path>], with the user's session. */
const ALLOWED = /^(|strategies|[0-9a-f-]{36}|[0-9a-f-]{36}\/leads|[0-9a-f-]{36}\/leads\/[0-9a-f-]{36})$/i;

async function proxy(req: NextRequest, ctx: { params: Promise<{ path?: string[] }> }) {
  const path = ((await ctx.params).path ?? []).join("/");
  if (!ALLOWED.test(path)) return problem(404, "not_found", "Unknown campaign endpoint");
  return forward(req, path ? `campaigns/${path}` : "campaigns");
}

export { proxy as GET, proxy as POST, proxy as PATCH, proxy as DELETE };
