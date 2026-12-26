"use client";

import { useEffect, useMemo, useRef, useState } from "react";

import { Field, Problem, button, input } from "@/components/crm/ui";
import { Logo, LogoMark } from "@/components/Logo";
import { APP_NAME } from "@/lib/config";
import { post } from "@/lib/crmClient";
import type { User } from "@/types/crm";

/** How long the page takes to lift away after a successful sign-in. */
const LEAVE_MS = 700;
/** The sign-in card opens from the corner on its own this long after the page appears. */
const AUTO_OPEN_MS = 1900;

/** What the example call card shows, one line after another. */
const SIGNALS = [
  { tag: "HEAR", text: "Customer asks about the price" },
  { tag: "ANSWER", text: "Price read from your catalogue" },
  { tag: "OBJECTION", text: "“Too expensive” · cheaper model offered" },
  { tag: "NEXT STEP", text: "Test drive agreed · follow-up saved" },
];
const SCORES = [38, 52, 61, 84];

const STEPS = [
  { n: "01", title: "Call", text: "The agent calls the lead you choose." },
  { n: "02", title: "Listen", text: "Every word is heard and shown live." },
  { n: "03", title: "Answer", text: "Replies come from your own catalogue." },
  { n: "04", title: "Follow up", text: "Objections handled, next step saved." },
];

/** The opening page: a video hero as on a product site, with the sign-in card in the top corner. */
export function SignInIntro({ onDone }: { onDone: (user: User) => void }) {
  const [open, setOpen] = useState(false);
  const [leaving, setLeaving] = useState(false);
  const touched = useRef(false);

  useEffect(() => {
    // On a phone the card would cover the headline, so there it waits for the button.
    if (window.innerWidth < 1024) return;
    const timer = setTimeout(() => !touched.current && setOpen(true), AUTO_OPEN_MS);
    return () => clearTimeout(timer);
  }, []);

  const toggle = (next: boolean) => {
    touched.current = true;
    setOpen(next);
  };

  const signedIn = async (user: User) => {
    setLeaving(true);
    await new Promise((resolve) => setTimeout(resolve, LEAVE_MS));
    onDone(user);
  };

  return (
    <div className={`fixed inset-0 z-50 overflow-y-auto bg-canvas ${leaving ? "intro-leaving" : ""}`}>
      <header className="sticky top-0 z-30 border-b border-slate-200/60 bg-white/80 backdrop-blur-[14px]">
        <div className="mx-auto flex h-16 max-w-7xl items-center gap-8 px-6">
          <a href="#top" className="intro-item flex items-center gap-2.5" style={{ "--d": "0ms" } as React.CSSProperties}>
            <Logo size={38} />
          </a>
          <nav className="hidden items-center gap-7 text-sm text-slate-600 md:flex">
            {[
              ["How it works", "#how"],
              ["Live calls", "#top"],
              ["Follow-ups", "#how"],
            ].map(([label, href], i) => (
              <a key={label} href={href} className="intro-item transition hover:text-slate-950" style={{ "--d": `${80 + i * 60}ms` } as React.CSSProperties}>
                {label}
              </a>
            ))}
          </nav>

          <div className="relative ml-auto">
            <button
              type="button"
              onClick={() => toggle(!open)}
              aria-expanded={open}
              className={`${button} intro-item px-5 py-2.5`}
              style={{ "--d": "250ms" } as React.CSSProperties}
            >
              Sign in
            </button>
            {open && <CornerSignIn onClose={() => toggle(false)} onDone={signedIn} />}
          </div>
        </div>
      </header>

      <section id="top" className="relative flex min-h-[calc(100vh-4rem)] items-center overflow-hidden">
        <HeroVideo />
        <Network />

        <div className="relative mx-auto grid w-full max-w-7xl items-center gap-12 px-6 py-16 lg:grid-cols-[1.1fr_1fr]">
          <div>
            <span className="eyebrow intro-item" style={{ "--d": "300ms" } as React.CSSProperties}>
              AI sales calls, heard live
            </span>
            <h1 className="mt-6 font-display text-5xl font-bold leading-[1.02] tracking-tight text-slate-950 sm:text-7xl">
              <span className="intro-item block" style={{ "--d": "450ms" } as React.CSSProperties}>Every call</span>
              <span className="intro-item block" style={{ "--d": "580ms" } as React.CSSProperties}>answered.</span>
              <span className="intro-item text-flow block pb-2" style={{ "--d": "710ms" } as React.CSSProperties}>
                Every lead won.
              </span>
            </h1>
            <p className="intro-item mt-6 max-w-xl text-lg leading-relaxed text-slate-700" style={{ "--d": "900ms" } as React.CSSProperties}>
              {APP_NAME} calls your leads, answers from your own catalogue, handles objections and agrees the next
              step, while you watch every word live.
            </p>
            <div className="intro-item mt-8 flex flex-wrap gap-3" style={{ "--d": "1050ms" } as React.CSSProperties}>
              <button type="button" onClick={() => toggle(true)} className={`${button} px-6 py-3 text-[15px]`}>
                Sign in to your console
              </button>
              <a
                href="#how"
                className="inline-flex items-center rounded-full border border-slate-300 bg-white/90 px-6 py-3 text-[15px] font-semibold text-slate-900 backdrop-blur transition hover:border-brand-300"
              >
                See how it works
              </a>
            </div>
            <p className="intro-item mt-6 text-sm text-slate-600" style={{ "--d": "1200ms" } as React.CSSProperties}>
              Speaks with your customers in their language, on a real phone line.
            </p>
          </div>

          <div className="intro-card hidden justify-self-end lg:mt-56 lg:block" style={{ "--d": "800ms" } as React.CSSProperties}>
            <SignalCard />
          </div>
        </div>
      </section>

      <section id="how" className="relative border-t border-slate-200/70 bg-white/50 py-24 backdrop-blur">
        <div className="mx-auto max-w-6xl px-6 text-center">
          <span className="eyebrow">How it works</span>
          <h2 className="mt-4 font-display text-4xl font-bold tracking-tight text-slate-950">One loop on every call.</h2>
          <p className="mt-3 text-slate-600">From the first hello to the next step, without a lead slipping through.</p>
          <ol className="relative mt-14 grid gap-10 sm:grid-cols-2 lg:grid-cols-4">
            <span className="absolute left-[12%] right-[12%] top-7 hidden h-px bg-gradient-to-r from-brand-300 via-gold-400 to-brand-300 lg:block" aria-hidden="true" />
            {STEPS.map((step, i) => (
              <li key={step.n} className="relative">
                <span
                  className={`mx-auto flex h-14 w-14 items-center justify-center rounded-full font-mono text-sm ${
                    i === 2 ? "bg-gradient-to-br from-brand-500 to-accent-400 text-white shadow-[0_0_24px_-4px_rgb(19_171_123/0.8)]" : "border border-slate-200 bg-white text-brand-700"
                  }`}
                >
                  {step.n}
                </span>
                <h3 className={`mt-4 font-display text-lg font-bold ${i === 2 ? "text-brand-600" : "text-slate-950"}`}>{step.title}</h3>
                <p className="mt-1 text-sm text-slate-600">{step.text}</p>
              </li>
            ))}
          </ol>
        </div>
      </section>
    </div>
  );
}

/** The sign-in card that opens out of the top-right corner. */
function CornerSignIn({ onClose, onDone }: { onClose: () => void; onDone: (user: User) => void }) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const box = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    const onClick = (e: MouseEvent) => {
      const target = e.target as HTMLElement;
      if (box.current && !box.current.contains(target) && !target.closest("[aria-expanded]")) onClose();
    };
    window.addEventListener("keydown", onKey);
    window.addEventListener("mousedown", onClick);
    box.current?.querySelector("input")?.focus();
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("mousedown", onClick);
    };
  }, [onClose]);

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
    <div
      ref={box}
      role="dialog"
      aria-label="Sign in"
      className="corner-pop fixed inset-x-4 top-20 z-40 sm:absolute sm:inset-x-auto sm:right-0 sm:top-full sm:mt-3 sm:w-[380px]"
    >
      <div className="relative overflow-hidden rounded-2xl border border-slate-200 bg-white p-7 shadow-[0_30px_60px_-20px_rgb(6_60_45/0.35)]">
        <span className="intro-scan pointer-events-none absolute inset-x-0 top-0 h-16" aria-hidden="true" />
        <p className="flex items-center gap-2 font-mono text-[11px] uppercase tracking-[0.16em] text-slate-700">
          <span className="relative flex h-2 w-2">
            <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-brand-400 opacity-75" />
            <span className="relative inline-flex h-2 w-2 rounded-full bg-brand-500" />
          </span>
          Sales console
        </p>
        <h2 className="mt-4 font-display text-2xl font-bold text-slate-950">Welcome back</h2>
        <p className="mt-1 text-sm text-slate-500">Sign in to watch and run your calls.</p>
        <form onSubmit={submit} className="mt-5 space-y-4">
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
    </div>
  );
}

/** The looping background video, washed out towards the text as on a product site. */
function HeroVideo() {
  const video = useRef<HTMLVideoElement>(null);

  useEffect(() => {
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) video.current?.pause();
  }, []);

  return (
    <div className="hero-media pointer-events-none absolute inset-0" aria-hidden="true">
      <video
        ref={video}
        className="h-full w-full scale-105 object-cover saturate-[0.85]"
        src="/intro/call-center.mp4"
        poster="/intro/call-center.jpg"
        autoPlay muted loop playsInline
      />
      <div className="absolute inset-0 bg-[linear-gradient(90deg,rgb(245_251_248/0.96)_0%,rgb(245_251_248/0.86)_38%,rgb(245_251_248/0.35)_68%,rgb(245_251_248/0.15)_100%)]" />
      <div className="absolute inset-0 bg-[linear-gradient(180deg,rgb(245_251_248/0.5)_0%,transparent_25%,transparent_70%,rgb(245_251_248/0.95)_100%)]" />
      <div className="absolute inset-0 bg-[radial-gradient(40rem_28rem_at_0%_0%,rgb(250_226_160/0.35),transparent_60%)]" />
    </div>
  );
}

/** An example call: steps typed out one after another, with the intent score rising. */
function SignalCard() {
  const [step, setStep] = useState(0);
  const [typed, setTyped] = useState(0);
  const signal = SIGNALS[step];

  useEffect(() => {
    if (typed < signal.text.length) {
      const timer = setTimeout(() => setTyped((n) => n + 1), 28);
      return () => clearTimeout(timer);
    }
    const timer = setTimeout(() => {
      setStep((s) => (s + 1) % SIGNALS.length);
      setTyped(0);
    }, 1800);
    return () => clearTimeout(timer);
  }, [typed, signal.text.length]);

  return (
    <div className="panel relative w-[420px] overflow-hidden bg-white/80 p-6">
      <span className="intro-scan pointer-events-none absolute inset-x-0 top-0 h-16" aria-hidden="true" />
      <p className="flex items-center gap-2 font-mono text-xs uppercase tracking-[0.14em] text-slate-800">
        <span className="h-2 w-2 rounded-full bg-brand-500" />
        Live signal · Example call
      </p>
      <p className="mt-4 min-h-[1.5rem] font-mono text-[13px] text-slate-800">
        <span className="mr-2 font-bold text-brand-600">{signal.tag}</span>
        {signal.text.slice(0, typed)}
        <span className="ml-0.5 inline-block h-3.5 w-[2px] translate-y-0.5 animate-pulse bg-brand-500" />
      </p>
      <div className="mt-3 h-px bg-slate-200" />
      <ul className="mt-4 space-y-2">
        {SIGNALS.map((s, i) => (
          <li key={s.tag} className={`flex items-center gap-2 text-xs transition-opacity duration-500 ${i < step ? "opacity-100" : "opacity-30"}`}>
            <span className={`h-1.5 w-1.5 rounded-full ${i < step ? "bg-brand-500" : "bg-slate-300"}`} />
            <span className="font-mono text-slate-500">{s.tag}</span>
          </li>
        ))}
      </ul>
      <p className="mt-6 text-sm text-slate-600">
        Intent score <span className="font-display text-2xl font-bold text-slate-950">{SCORES[step]}</span>/100
      </p>
      <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-slate-200">
        <div className="h-full rounded-full bg-gradient-to-r from-brand-500 to-gold-400 transition-[width] duration-700" style={{ width: `${SCORES[step]}%` }} />
      </div>
      <div className="mt-5 flex flex-wrap gap-2">
        {["Automotive", "Real estate", "Retail", "Education"].map((tag, i) => (
          <span
            key={tag}
            className={`rounded-full border px-3 py-1 text-xs font-medium transition-colors duration-500 ${
              i === step ? "border-brand-500 bg-brand-500 text-white" : "border-slate-200 bg-white text-slate-700"
            }`}
          >
            {tag}
          </span>
        ))}
      </div>
    </div>
  );
}

/** The opening splash: the logo with rings spreading out from it. */
export function Splash() {
  return (
    <div role="status" className="splash fixed inset-0 z-50 flex flex-col items-center justify-center bg-canvas">
      <div className="intro-glow pointer-events-none absolute inset-0" aria-hidden="true" />
      <div className="relative flex h-20 w-20 items-center justify-center">
        <span className="splash-ring absolute inset-0 rounded-[22px] border-2 border-brand-400" aria-hidden="true" />
        <span className="splash-ring absolute inset-0 rounded-[22px] border-2 border-gold-400" style={{ animationDelay: "0.6s" }} aria-hidden="true" />
        <LogoMark size={80} className="relative drop-shadow-[0_12px_32px_rgb(19_171_123/0.55)]" />
      </div>
      <p className="intro-item relative mt-8 font-display text-2xl font-bold text-slate-950" style={{ "--d": "200ms" } as React.CSSProperties}>
        Sales<span className="text-brand-600">Agent</span>
      </p>
      <p className="intro-item relative mt-2 font-mono text-[11px] uppercase tracking-[0.2em] text-brand-700" style={{ "--d": "350ms" } as React.CSSProperties}>
        Loading
      </p>
    </div>
  );
}

/** A slowly drifting web of dots and lines that draws itself in, over the right of the hero. */
function Network() {
  const { nodes, edges } = useMemo(() => {
    let seed = 7;
    const rand = () => ((seed = (seed * 16807) % 2147483647) - 1) / 2147483646;
    const nodes = Array.from({ length: 52 }, () => {
      const angle = rand() * Math.PI * 2;
      const radius = Math.sqrt(rand()) * 360;
      return { x: 820 + Math.cos(angle) * radius * 1.1, y: 380 + Math.sin(angle) * radius, r: 1.6 + rand() * 2.6 };
    });
    const edges: [number, number][] = [];
    nodes.forEach((a, i) => {
      nodes
        .map((b, j) => ({ j, d: (a.x - b.x) ** 2 + (a.y - b.y) ** 2 }))
        .filter(({ j }) => j !== i)
        .sort((p, q) => p.d - q.d)
        .slice(0, 2)
        .forEach(({ j }) => {
          if (!edges.some(([p, q]) => (p === j && q === i) || (p === i && q === j))) edges.push([i, j]);
        });
    });
    return { nodes, edges };
  }, []);

  return (
    <svg className="pointer-events-none absolute inset-0 h-full w-full" viewBox="0 0 1200 760" preserveAspectRatio="xMidYMid slice" aria-hidden="true">
      <g className="network-drift">
        {edges.map(([a, b], i) => (
          <line
            key={`${a}-${b}`}
            x1={nodes[a].x} y1={nodes[a].y} x2={nodes[b].x} y2={nodes[b].y}
            pathLength={1}
            className="network-line"
            stroke={i % 3 === 0 ? "#e2a62a" : "#13ab7b"}
            style={{ animationDelay: `${300 + i * 25}ms` }}
          />
        ))}
        {nodes.map((n, i) => (
          <circle
            key={i}
            cx={n.x} cy={n.y} r={n.r}
            className="network-dot"
            fill={i % 4 === 0 ? "#e2a62a" : "#13ab7b"}
            style={{ animationDelay: `${(i % 9) * 0.4}s, ${400 + i * 20}ms` }}
          />
        ))}
      </g>
    </svg>
  );
}
