export class CrmError extends Error {
  constructor(
    message: string,
    public status: number,
    public code = "",
    public details?: unknown,
  ) {
    super(message);
  }
}

type Params = Record<string, string | number | boolean | null | undefined>;

async function request<T>(method: string, url: string, body?: unknown): Promise<T> {
  let res: Response;
  try {
    res = await fetch(url, {
      method,
      cache: "no-store",
      ...(body === undefined ? {} : { headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
    });
  } catch {
    throw new CrmError("Could not reach the server.", 0);
  }
  if (!res.ok) {
    const error = ((await res.json().catch(() => null)) as { error?: { code: string; message: string; details?: unknown } } | null)?.error;
    let message = error?.message ?? `Request failed (HTTP ${res.status})`;
    if (Array.isArray(error?.details)) {
      // FastAPI validation errors: [{loc: ["body", "email"], msg}]
      const fields = (error.details as { loc?: unknown[]; msg?: string }[]).map((d) => {
        const field = (d.loc ?? []).filter((p) => p !== "body").join(" ").replaceAll("_", " ");
        return `${field ? `${field}: ` : ""}${(d.msg ?? "invalid").replace(/^Value error, /, "")}`;
      });
      if (fields.length) message = fields.join("; ");
    }
    throw new CrmError(message, res.status, error?.code, error?.details);
  }
  const text = res.status === 204 ? "" : await res.text();
  return (text ? JSON.parse(text) : undefined) as T;
}

/** `path` is below /api, for example "crm/customers". Empty parameters are left out. */
export function get<T>(path: string, params: Params = {}): Promise<T> {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== null && value !== "" && value !== false) query.set(key, String(value));
  }
  return request<T>("GET", `/api/${path}${query.size ? `?${query}` : ""}`);
}

export const post = <T>(path: string, body: unknown = {}) => request<T>("POST", `/api/${path}`, body);
export const put = <T>(path: string, body: unknown) => request<T>("PUT", `/api/${path}`, body);
export const patch = <T>(path: string, body: unknown) => request<T>("PATCH", `/api/${path}`, body);
export const remove = (path: string) => request<void>("DELETE", `/api/${path}`);
