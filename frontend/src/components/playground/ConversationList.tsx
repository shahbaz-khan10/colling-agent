import { Icon } from "@/components/Icon";
import type { Conversation } from "@/types/ai";

export function ConversationList({
  conversations,
  activeId,
  onSelect,
  onDelete,
  disabled,
}: {
  conversations: Conversation[];
  activeId: string | null;
  onSelect: (id: string) => void;
  onDelete: (id: string) => void;
  disabled: boolean;
}) {
  if (conversations.length === 0) {
    return <p className="px-3 py-4 text-sm text-slate-500">No conversations yet.</p>;
  }
  return (
    <ul className="space-y-1 p-2">
      {conversations.map((c) => {
        const active = c.id === activeId;
        return (
          <li key={c.id} className="group relative">
            <button
              type="button"
              disabled={disabled}
              onClick={() => onSelect(c.id)}
              aria-current={active ? "true" : undefined}
              className={`w-full rounded-md px-3 py-2 pr-9 text-left disabled:cursor-not-allowed ${
                active ? "bg-brand-50" : "hover:bg-slate-100"
              }`}
            >
              <p className={`truncate text-sm ${active ? "font-medium text-brand-700" : "text-slate-800"}`}>
                {c.title || "Untitled conversation"}
              </p>
              <p className="text-xs text-slate-500">
                {c.response_mode === "phone" ? "Phone" : "Chat"} · {c.message_count} messages
              </p>
            </button>
            <button
              type="button"
              disabled={disabled}
              onClick={() => onDelete(c.id)}
              className="absolute right-1.5 top-2 rounded p-1 text-slate-400 hover:bg-slate-200 hover:text-red-600 disabled:cursor-not-allowed"
              aria-label={`Delete conversation ${c.title || ""}`.trim()}
            >
              <Icon name="trash" className="h-4 w-4" />
            </button>
          </li>
        );
      })}
    </ul>
  );
}
