import { type NextRequest } from "next/server";

import { backendInternalUrl } from "@/lib/config";

/**
 * Server-side only. The login token stays in an httpOnly cookie: scripts in the
 * browser never see it, and only this server adds it to requests to the backend.
 */
const COOKIE = "crm_session";

export function sessionCookie(req: NextRequest, value: string, expires: Date): string {
  const secure = (req.headers.get("x-forwarded-proto") ?? req.nextUrl.protocol).startsWith("https");
  return `${COOKIE}=${value}; Path=/api; HttpOnly; SameSite=Strict; Expires=${expires.toUTCString()}${secure ? "; Secure" : ""}`;
}

export function problem(status: number, code: string, message: string): Response {
  return Response.json({ error: { code, message } }, { status });
}

/** Another website must not be able to change anything with the user's cookie. */
export function isForeign(req: NextRequest): boolean {
  if (req.method === "GET") return false;
  const origin = req.headers.get("origin");
  if (!origin) return req.headers.get("sec-fetch-site") === "cross-site";
  try {
    return new URL(origin).host !== (req.headers.get("x-forwarded-host") ?? req.headers.get("host"));
  } catch {
    return true;
  }
}

export const foreign = () => problem(403, "foreign_origin", "This request came from another website.");

/** The user's login, for requests from this server to the backend. */
export function sessionHeader(req: NextRequest): Record<string, string> {
  const token = req.cookies.get(COOKIE)?.value;
  return token ? { Authorization: `Bearer ${token}` } : {};
}

export async function forward(req: NextRequest, path: string, method = req.method): Promise<Response> {
  if (isForeign(req)) return foreign();
  const headers: Record<string, string> = { Accept: "application/json", ...sessionHeader(req) };
  const init: RequestInit = { method, headers, cache: "no-store", signal: req.signal };
  if (req.method !== "GET" && req.method !== "DELETE") {
    headers["Content-Type"] = "application/json";
    init.body = await req.text();
  }
  let upstream: Response;
  try {
    upstream = await fetch(`${backendInternalUrl()}/api/v1/${path}${req.nextUrl.search}`, init);
  } catch {
    return problem(502, "backend_unreachable", "The backend API is unreachable.");
  }
  const answer = new Headers({ "Cache-Control": "no-store", "Content-Type": upstream.headers.get("content-type") ?? "application/json" });
  const file = upstream.headers.get("content-disposition"); // an exported report
  if (file) {
    answer.set("Content-Disposition", file);
    answer.set("X-Content-Type-Options", "nosniff");
  }
  return new Response(upstream.status === 204 ? null : upstream.body, { status: upstream.status, headers: answer });
}
