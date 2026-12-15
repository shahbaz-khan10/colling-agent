export const APP_NAME = process.env.NEXT_PUBLIC_APP_NAME || "AI Sales Calling Agent";

/** Server-side only: where the Next.js server reaches the FastAPI backend. */
export function backendInternalUrl(): string {
  return (process.env.BACKEND_INTERNAL_URL || "http://localhost:8000").replace(/\/+$/, "");
}

/**
 * Server-side only: the backend address as the user's browser sees it. Used for
 * the voice WebSocket, which cannot go through the Next.js server.
 */
export function backendPublicUrl(): string {
  return (process.env.BACKEND_PUBLIC_URL || "http://localhost:8000").replace(/\/+$/, "");
}

export const STATUS_POLL_INTERVAL_MS = 15_000;
