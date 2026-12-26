import { useId } from "react";

/** The handset from the mark, drawn in a 24-unit box. */
const HANDSET =
  "M22 16.92v3a2 2 0 0 1-2.18 2 19.79 19.79 0 0 1-8.63-3.07 19.5 19.5 0 0 1-6-6 19.79 19.79 0 0 1-3.07-8.67A2 2 0 0 1 4.11 2h3a2 2 0 0 1 2 1.72 12.84 12.84 0 0 0 .7 2.81 2 2 0 0 1-.45 2.11L8.09 9.91a16 16 0 0 0 6 6l1.27-1.27a2 2 0 0 1 2.11-.45 12.84 12.84 0 0 0 2.81.7A2 2 0 0 1 22 16.92z";

/** The app's mark: a handset sending out a white and a gold wave, on a green-to-teal tile. */
export function LogoMark({ size = 36, className = "" }: { size?: number; className?: string }) {
  const id = useId();
  return (
    <svg width={size} height={size} viewBox="0 0 64 64" className={`shrink-0 ${className}`} aria-hidden="true">
      <defs>
        <linearGradient id={`${id}g`} x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stopColor="#19c48c" />
          <stop offset="1" stopColor="#0e9aae" />
        </linearGradient>
        <linearGradient id={`${id}h`} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stopColor="#fff" stopOpacity="0.28" />
          <stop offset="0.5" stopColor="#fff" stopOpacity="0" />
        </linearGradient>
      </defs>
      <rect width="64" height="64" rx="18" fill={`url(#${id}g)`} />
      <rect width="64" height="64" rx="18" fill={`url(#${id}h)`} />
      <path d={HANDSET} transform="translate(10 21) scale(1.42)" fill="#fff" />
      <path d="M35 18a12 12 0 0 1 11 11" fill="none" stroke="#fff" strokeWidth="4.4" strokeLinecap="round" />
      <path d="M35 9a21 21 0 0 1 20 20" fill="none" stroke="#f6c244" strokeWidth="4.4" strokeLinecap="round" />
    </svg>
  );
}

/** The mark with the "SalesAgent" name beside it, and an optional line under the name. */
export function Logo({ size = 36, tagline, className = "" }: { size?: number; tagline?: string; className?: string }) {
  return (
    <span className={`flex items-center gap-2.5 ${className}`}>
      <LogoMark size={size} className="drop-shadow-[0_6px_14px_rgb(19_171_123/0.35)]" />
      <span className="min-w-0 leading-tight">
        <span className="block truncate font-display text-[17px] font-bold text-slate-950">
          Sales<span className="text-brand-600">Agent</span>
        </span>
        {tagline && (
          <span className="block truncate font-mono text-[10px] font-medium uppercase tracking-[0.18em] text-brand-700">{tagline}</span>
        )}
      </span>
    </span>
  );
}
