"use client";

import Link from "next/link";
import { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";

import { SignInIntro, Splash } from "@/components/crm/SignInIntro";
import { Problem } from "@/components/crm/ui";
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

/** The first time the app opens in a tab, the splash stays up at least this long. */
const SPLASH_MS = 1300;

/** When the opening splash may end: fixed once per page load, so repeated checks agree. */
let splashUntil: number | null = null;
function splashDone(): Promise<void> {
  if (splashUntil === null) {
    const firstOpen = !sessionStorage.getItem("intro-seen");
    sessionStorage.setItem("intro-seen", "1");
    splashUntil = firstOpen ? Date.now() + SPLASH_MS : 0;
  }
  return new Promise((resolve) => setTimeout(resolve, Math.max(0, (splashUntil ?? 0) - Date.now())));
}

/** Things inside a page that rise into view one after another. */
const REVEAL = "h1, .eyebrow, .panel, table";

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
  const [justSignedIn, setJustSignedIn] = useState(false);

  const refreshReminders = useCallback(() => {
    get<Reminders>("crm/reminders").then(setReminders, () => undefined);
  }, []);

  const enter = useCallback(
    async (who?: User) => {
      // After signing in the intro stays on screen (faded out) until the session is ready.
      if (!who) setState("loading");
      const splash = splashDone();
      try {
        setUser(who ?? (await get<User>("auth/me")));
        setColleagues(await get<Colleague[]>("auth/colleagues"));
        await splash;
        if (who) setJustSignedIn(true);
        setState("in");
        refreshReminders();
      } catch (e) {
        await splash;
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

  if (state === "loading") return <Splash />;
  if (state === "error") return <Problem message={error} onRetry={() => void enter()} />;
  if (state === "out" || !user) return <SignInIntro onDone={(u) => void enter(u)} />;

  const signOut = async () => {
    await post("auth/logout").catch(() => undefined);
    setJustSignedIn(false);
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

  if (bare) {
    return (
      <SessionContext.Provider value={session}>
        <Reveal strong={justSignedIn}>{children}</Reveal>
      </SessionContext.Provider>
    );
  }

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
      <Reveal strong={justSignedIn}>{children}</Reveal>
    </SessionContext.Provider>
  );
}

/**
 * Lets the page's headings and panels rise into view one after another. Just after signing in
 * it is slower and the sidebar and top bar slide in too. Panels that appear in the first two
 * seconds (once their data has loaded) join in.
 */
function Reveal({ strong, children }: { strong: boolean; children: React.ReactNode }) {
  const box = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const root = box.current;
    if (!root) return;
    const start = performance.now();
    const base = strong ? 350 : 0;
    const step = strong ? 80 : 45;
    let count = 0;
    const show = (el: Element) => {
      if (!(el instanceof HTMLElement) || el.dataset.revealed) return;
      el.dataset.revealed = "1";
      const late = performance.now() - start;
      el.style.animationDelay = `${Math.max(0, base + Math.min(count++, 12) * step - late)}ms`;
      el.classList.add("reveal-item");
      el.addEventListener("animationend", () => el.classList.remove("reveal-item"), { once: true });
    };
    root.querySelectorAll(REVEAL).forEach(show);
    const watcher = new MutationObserver(() => root.querySelectorAll(REVEAL).forEach(show));
    watcher.observe(root, { childList: true, subtree: true });
    const stop = setTimeout(() => watcher.disconnect(), 2000);

    if (strong) {
      document.body.classList.add("just-entered");
      setTimeout(() => document.body.classList.remove("just-entered"), 1600);
    }
    return () => {
      clearTimeout(stop);
      watcher.disconnect();
    };
  }, [strong]);

  return <div ref={box}>{children}</div>;
}

function initials(name: string): string {
  return name.split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0]?.toUpperCase()).join("") || "?";
}
