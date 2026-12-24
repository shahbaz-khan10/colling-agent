"use client";

import Link from "next/link";
import { createContext, useCallback, useContext, useEffect, useState } from "react";

import { Field, Loading, Problem, button, input } from "@/components/crm/ui";
import { Icon } from "@/components/Icon";
import { CrmError, get, post } from "@/lib/crmClient";
import type { Colleague, Reminders, User } from "@/types/crm";

interface Session {
  user: User;
  colleagues: Colleague[];
  isAdmin: boolean;
  nameOf: (id: string | null) => string;
  /** Show the sign-in form again when the session has ended. */
  expired: () => void;
  refreshReminders: () => void;
  signOut: () => Promise<void>;
}

const SessionContext = createContext<Session | null>(null);

export function useSession(): Session {
  const session = useContext(SessionContext);
  if (!session) throw new Error("useSession needs <SignedIn>");
  return session;
}

/** Shows its children to signed-in users, and the sign-in form to everyone else. */
export function SignedIn({ children, bare = false }: { children: React.ReactNode; bare?: boolean }) {
  const [user, setUser] = useState<User | null>(null);
  const [colleagues, setColleagues] = useState<Colleague[]>([]);
  const [reminders, setReminders] = useState<Reminders | null>(null);
  const [state, setState] = useState<"loading" | "out" | "in" | "error">("loading");
  const [error, setError] = useState("");

  const refreshReminders = useCallback(() => {
    get<Reminders>("crm/reminders").then(setReminders, () => undefined);
  }, []);

  const enter = useCallback(
    async (who?: User) => {
      setState("loading");
      try {
        setUser(who ?? (await get<User>("auth/me")));
        setColleagues(await get<Colleague[]>("auth/colleagues"));
        setState("in");
        refreshReminders();
      } catch (e) {
        if (e instanceof CrmError && e.status === 401) return setState("out");
        setError(e instanceof Error ? e.message : "Something went wrong.");
        setState("error");
      }
    },
    [refreshReminders],
  );

  useEffect(() => {
    void enter();
  }, [enter]);

  useEffect(() => {
    if (state !== "in") return;
    const timer = setInterval(refreshReminders, 60_000);
    return () => clearInterval(timer);
  }, [state, refreshReminders]);

  if (state === "loading") return <Loading />;
  if (state === "error") return <Problem message={error} onRetry={() => void enter()} />;
  if (state === "out" || !user) return <SignInForm onDone={(u) => void enter(u)} />;

  const signOut = async () => {
    await post("auth/logout").catch(() => undefined);
    setUser(null);
    setReminders(null);
    setState("out");
  };
  const session: Session = {
    user,
    colleagues,
    isAdmin: user.role !== "member",
    nameOf: (id) => (id === null ? "Nobody" : (colleagues.find((c) => c.id === id)?.full_name ?? "Former colleague")),
    expired: () => setState("out"),
    refreshReminders,
    signOut,
  };
  const open = (reminders?.overdue ?? 0) + (reminders?.due_soon ?? 0);

  if (bare) return <SessionContext.Provider value={session}>{children}</SessionContext.Provider>;

  return (
    <SessionContext.Provider value={session}>
      <div className="mb-4 flex flex-wrap items-center justify-end gap-x-4 gap-y-1 text-sm text-slate-600">
        {open > 0 && reminders && (
          <Link
            href="/follow-ups"
            className={`mr-auto inline-flex items-center gap-2 rounded-full border px-3 py-1 text-xs font-semibold ${reminders.overdue ? "border-red-200 bg-red-50 text-red-700" : "border-amber-200 bg-amber-50 text-amber-800"}`}
          >
            {[
              reminders.overdue ? `${reminders.overdue} overdue` : "",
              reminders.due_soon ? `${reminders.due_soon} due within 24 hours` : "",
            ]
              .filter(Boolean)
              .join(", ")}
          </Link>
        )}
        <span className="flex items-center gap-2">
          <span className="flex h-7 w-7 items-center justify-center rounded-full bg-gradient-to-br from-brand-500 to-accent-400 text-[11px] font-bold text-white">
            {initials(user.full_name)}
          </span>
          <span className="font-medium text-slate-800">{user.full_name}</span>
        </span>
        <button
          type="button"
          onClick={() => void signOut()}
          className="rounded-lg border border-slate-200 px-2.5 py-1 text-xs font-medium text-slate-600 transition hover:border-slate-300 hover:text-slate-900"
        >
          Sign out
        </button>
      </div>
      {children}
    </SessionContext.Provider>
  );
}

function initials(name: string): string {
  return name.split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0]?.toUpperCase()).join("") || "?";
}

function SignInForm({ onDone }: { onDone: (user: User) => void }) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      onDone(await post<User>("auth/login", { email, password }));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Sign-in failed.");
      setBusy(false);
    }
  };

  return (
    <div className="panel relative mx-auto mt-6 max-w-md overflow-hidden p-8 sm:mt-12">
      <span className="pointer-events-none absolute -top-24 left-1/2 h-48 w-72 -translate-x-1/2 rounded-full bg-brand-600/25 blur-3xl" aria-hidden="true" />
      <div className="relative mb-6 text-center">
        <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-2xl bg-gradient-to-br from-brand-500 to-accent-400 text-white shadow-[0_0_32px_-4px_rgb(108_92_246/0.8)]">
          <Icon name="phone" className="h-5 w-5" />
        </div>
        <h2 className="mt-4 text-xl font-bold text-slate-950">Welcome back</h2>
        <p className="mt-1 text-sm text-slate-500">Sign in to your sales console.</p>
      </div>
      <form onSubmit={submit} className="relative space-y-4">
        <Field label="E-mail address">
          <input type="email" autoComplete="username" required value={email} onChange={(e) => setEmail(e.target.value)} className={input} />
        </Field>
        <Field label="Password">
          <input
            type="password" autoComplete="current-password" required value={password}
            onChange={(e) => setPassword(e.target.value)} className={input}
          />
        </Field>
        {error && <Problem message={error} />}
        <button type="submit" disabled={busy} className={`${button} w-full py-2.5`}>
          {busy ? "Signing in…" : "Sign in"}
        </button>
      </form>
    </div>
  );
}
