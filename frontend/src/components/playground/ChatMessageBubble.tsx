import { Icon } from "@/components/Icon";

export interface ChatItem {
  key: string;
  role: "user" | "assistant";
  content: string;
  pending?: boolean;
  latencyMs?: number | null;
  firstTokenMs?: number | null;
  completionTokens?: number | null;
  guardrailRules?: string[];
  truncated?: boolean;
  /** Catalogue products the reply was based on. */
  basedOn?: string[];
}

function formatSeconds(ms: number): string {
  return ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toFixed(1)} s`;
}

export function ChatMessageBubble({ item }: { item: ChatItem }) {
  const isUser = item.role === "user";
  const meta: string[] = [];
  if (!isUser && !item.pending) {
    if (item.latencyMs != null) meta.push(formatSeconds(item.latencyMs));
    if (item.firstTokenMs != null) meta.push(`first words ${formatSeconds(item.firstTokenMs)}`);
    if (item.completionTokens != null) meta.push(`${item.completionTokens} tokens`);
  }

  return (
    <div className={`flex ${isUser ? "justify-end" : "justify-start"}`}>
      <div className={`max-w-[85%] sm:max-w-[75%] ${isUser ? "items-end" : "items-start"} flex flex-col gap-1`}>
        <div
          className={`whitespace-pre-wrap rounded-2xl px-4 py-2.5 text-sm leading-relaxed ${
            isUser ? "rounded-br-sm bg-brand-600 text-white" : "rounded-bl-sm border border-slate-200 bg-surface text-slate-900"
          }`}
        >
          {item.content}
          {item.pending && (
            <span className="inline-flex gap-1 align-middle" aria-label="Assistant is replying">
              {item.content && <span className="w-1" />}
              {[0, 150, 300].map((d) => (
                <span
                  key={d}
                  className="h-1.5 w-1.5 animate-pulse rounded-full bg-slate-400"
                  style={{ animationDelay: `${d}ms` }}
                />
              ))}
            </span>
          )}
        </div>
        {(meta.length > 0 || item.guardrailRules?.length || item.truncated || item.basedOn?.length) && (
          <div className="flex flex-wrap items-center gap-2 px-1 text-[11px] text-slate-500">
            {meta.length > 0 && <span className="tabular-nums">{meta.join(" · ")}</span>}
            {item.guardrailRules && item.guardrailRules.length > 0 && (
              <span
                className="inline-flex items-center gap-1 rounded bg-amber-50 px-1.5 py-0.5 font-medium text-amber-700 ring-1 ring-inset ring-amber-200"
                title={`Unverified claim removed: ${item.guardrailRules.join(", ")}`}
              >
                <Icon name="shield" className="h-3 w-3" />
                Safety check: {item.guardrailRules.join(", ")}
              </span>
            )}
            {item.basedOn && item.basedOn.length > 0 && (
              <span
                className="inline-flex items-center gap-1 rounded bg-indigo-50 px-1.5 py-0.5 font-medium text-indigo-700 ring-1 ring-inset ring-indigo-200"
                data-testid="based-on"
                title="Product facts given to the AI for this reply"
              >
                <Icon name="box" className="h-3 w-3" />
                From catalogue: {item.basedOn.join(", ")}
              </span>
            )}
            {item.truncated && (
              <span className="rounded bg-slate-100 px-1.5 py-0.5 font-medium text-slate-600">Shortened</span>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
