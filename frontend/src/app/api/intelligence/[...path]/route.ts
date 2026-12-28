import { type NextRequest } from "next/server";

import { forward, problem } from "@/lib/session";

export const dynamic = "force-dynamic";

/** Server-side proxy: /api/intelligence/<path> → backend /api/v1/intelligence/<path>, with the user's session. */
const ALLOWED = /^(products|products\/[0-9a-f-]{36}\/market|reports|reports\/batch|reports\/[0-9a-f-]{36}(\/(prospects|export|discover))?|reports\/[0-9a-f-]{36}\/prospects\/[0-9a-f-]{36}\/verify|discovery\/(industries|suggest))$/i;

async function proxy(req: NextRequest, ctx: { params: Promise<{ path: string[] }> }) {
  const path = (await ctx.params).path.join("/");
  if (!ALLOWED.test(path)) return problem(404, "not_found", "Unknown product intelligence endpoint");
  return forward(req, `intelligence/${path}`);
}

export { proxy as GET, proxy as POST, proxy as PUT };
