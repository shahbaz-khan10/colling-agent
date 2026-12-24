import { type NextRequest } from "next/server";

import { forward, problem } from "@/lib/session";

export const dynamic = "force-dynamic";

/** Server-side proxy: /api/crm/<path> → backend /api/v1/crm/<path>, with the user's session. */
const ALLOWED = /^(customers(\/[0-9a-f-]{36}(\/(timeline|notes))?)?|(leads|calls|followups)(\/[0-9a-f-]{36})?|calls\/[0-9a-f-]{36}\/hangup|reminders|playbook)$/i;

async function proxy(req: NextRequest, ctx: { params: Promise<{ path: string[] }> }) {
  const path = (await ctx.params).path.join("/");
  if (!ALLOWED.test(path)) return problem(404, "not_found", "Unknown CRM endpoint");
  return forward(req, `crm/${path}`);
}

export { proxy as DELETE, proxy as GET, proxy as POST, proxy as PUT };
