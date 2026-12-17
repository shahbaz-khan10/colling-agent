import { type NextRequest } from "next/server";

import { forward, problem } from "@/lib/session";

export const dynamic = "force-dynamic";

/** Server-side proxy: /api/analytics/<path> → backend /api/v1/analytics/<path>, with the user's session. */
const ALLOWED = /^(overview|calls|sales|leads|agent-performance|conversion-funnel|filters|reports)$/;

export async function GET(req: NextRequest, ctx: { params: Promise<{ path: string[] }> }) {
  const path = (await ctx.params).path.join("/");
  if (!ALLOWED.test(path)) return problem(404, "not_found", "Unknown analytics endpoint");
  return forward(req, `analytics/${path}`);
}
