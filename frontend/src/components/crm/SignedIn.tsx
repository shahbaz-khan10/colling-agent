"use client";

import Link from "next/link";
import { createContext, useCallback, useContext, useEffect, useState } from "react";

import { Card } from "@/components/Card";
import { Field, Loading, Problem, button, input } from "@/components/crm/ui";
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
}

const SessionContext = createContext<Session | null>(null);

export function useSession(): Session {
  const session = useContext(SessionContext);
  if (!session) throw new Error("useSession needs <SignedIn>");
  return session;
}

/** Shows its children to signed-in users, and the sign-in form to everyone else. */
export function SignedIn({ children }: { children: React.ReactNode }) {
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
  };
  const open = (reminders?.overdue ?? 0) + (reminders?.due_soon ?? 0);

  return (
    <SessionContext.Provider value={session}>
      <div className="mb-4 flex flex-wrap items-center justify-end gap-x-4 gap-y-1 text-sm text-slate-600">
        {open > 0 && reminders && (
          <Link
            href="/follow-ups"
            className={`mr-auto rounded-md px-3 py-1.5 font-medium ${reminders.overdue ? "bg-red-50 text-red-700" : "bg-amber-50 text-amber-800"}`}
          >
            {[
              reminders.overdue ? `${reminders.overdue} overdue` : "",
              reminders.due_soon ? `${reminders.due_soon} due within 24 hours` : "",
            ]
              .filter(Boolean)
              .join(", ")}
          </Link>
        )}
        <span>{user.full_name}</span>
        <button type="button" onClick={() => void signOut()} className="font-medium text-brand-600 hover:underline">
          Sign out
        </button>
      </div>
      {children}
    </SessionContext.Provider>
  );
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
    <Card title="Sign in" className="mx-auto max-w-sm">
      <form onSubmit={submit} className="space-y-4">
        <p className="text-sm text-slate-600">Customer data is only shown to signed-in users.</p>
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
        <button type="submit" disabled={busy} className={`${button} w-full`}>
          {busy ? "Signing in…" : "Sign in"}
        </button>
      </form>
    </Card>
  );
}
