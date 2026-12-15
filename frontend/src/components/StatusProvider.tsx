"use client";

import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";

import { STATUS_POLL_INTERVAL_MS } from "@/lib/config";
import type { StatusReport } from "@/types/status";

interface SystemStatus {
  report: StatusReport | null;
  loading: boolean;
  /** Set when the frontend's own status route could not be reached. */
  error: string | null;
  refresh: () => void;
}

const StatusContext = createContext<SystemStatus | null>(null);

/** Polls the frontend's `/api/status` route (which checks backend + database)
 *  once for the whole shell, so every consumer shares one request loop. */
export function StatusProvider({ children }: { children: React.ReactNode }) {
  const [report, setReport] = useState<StatusReport | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const res = await fetch("/api/status", { cache: "no-store" });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      setReport((await res.json()) as StatusReport);
      setError(null);
    } catch {
      setError("Could not load system status");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
    const timer = setInterval(() => void load(), STATUS_POLL_INTERVAL_MS);
    return () => clearInterval(timer);
  }, [load]);

  const value = useMemo(
    () => ({ report, loading, error, refresh: () => void load() }),
    [report, loading, error, load],
  );
  return <StatusContext.Provider value={value}>{children}</StatusContext.Provider>;
}

export function useSystemStatus(): SystemStatus {
  const ctx = useContext(StatusContext);
  if (!ctx) throw new Error("useSystemStatus must be used inside <StatusProvider>");
  return ctx;
}
