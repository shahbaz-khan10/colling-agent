"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { useSession } from "@/components/crm/SignedIn";
import { CrmError } from "@/lib/crmClient";

/** Loads data again whenever `key` changes; an older answer never replaces a newer one. */
export function useLoad<T>(key: string, load: () => Promise<T>) {
  const { expired } = useSession();
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const latest = useRef(0);
  const run = useRef(load);
  const onExpired = useRef(expired);
  useEffect(() => {
    run.current = load;
    onExpired.current = expired;
  });

  const reload = useCallback(async () => {
    const mine = ++latest.current;
    setLoading(true);
    try {
      const result = await run.current();
      if (mine !== latest.current) return;
      setData(result);
      setError("");
    } catch (e) {
      if (mine !== latest.current) return;
      if (e instanceof CrmError && e.status === 401) return onExpired.current();
      setError(e instanceof Error ? e.message : "Something went wrong.");
    }
    setLoading(false);
  }, []);

  useEffect(() => {
    void reload();
  }, [key, reload]);

  return { data, error, loading, reload };
}

/** Runs a change and keeps its error message. */
export function useAction() {
  const { expired } = useSession();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const act = async (fn: () => Promise<unknown>): Promise<boolean> => {
    setBusy(true);
    setError("");
    try {
      await fn();
      return true;
    } catch (e) {
      if (e instanceof CrmError && e.status === 401) expired();
      setError(e instanceof Error ? e.message : "Something went wrong.");
      return false;
    } finally {
      setBusy(false);
    }
  };
  return { busy, error, act };
}

/** The value, once it has stopped changing for a moment. */
export function useDelayed<T>(value: T, ms = 300): T {
  const [delayed, setDelayed] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setDelayed(value), ms);
    return () => clearTimeout(timer);
  }, [value, ms]);
  return delayed;
}
