export function Card({
  title,
  children,
  className = "",
}: {
  title?: React.ReactNode;
  children: React.ReactNode;
  className?: string;
}) {
  return (
    <section className={`panel ${className}`}>
      {title && (
        <div className="flex items-center gap-2 border-b border-slate-200/80 px-5 py-3.5">
          <span className="h-3.5 w-1 rounded-full bg-gradient-to-b from-brand-400 to-accent-400" aria-hidden="true" />
          <h2 className="text-sm font-semibold text-slate-900">{title}</h2>
        </div>
      )}
      <div className="p-5">{children}</div>
    </section>
  );
}
