export type ComponentState = "ok" | "error" | "unknown";

export interface ComponentStatus {
  status: ComponentState;
  latencyMs: number | null;
  message: string | null;
}

export interface SystemInfo {
  name: string;
  version: string;
  environment: string;
  api_version: string;
  phase: number;
  docs_url: string | null;
  started_at: string;
  uptime_seconds: number;
}

/** Shape returned by the frontend's own `/api/status` route. */
export interface StatusReport {
  backend: ComponentStatus;
  database: ComponentStatus;
  /** AI model server + configured model (GET /api/v1/ai/health). */
  ai: ComponentStatus & { model: string | null };
  /** Speech-to-text model (GET /api/v1/stt/health). */
  stt: ComponentStatus & { model: string | null; device: string | null };
  system: SystemInfo | null;
  checkedAt: string;
}
