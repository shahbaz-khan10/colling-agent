"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { Icon } from "@/components/Icon";
import { ChatComposer } from "@/components/playground/ChatComposer";
import { ChatMessageBubble, type ChatItem } from "@/components/playground/ChatMessageBubble";
import { ConversationList } from "@/components/playground/ConversationList";
import { ModelStatus } from "@/components/playground/ModelStatus";
import {
  AIRequestError,
  PLAYGROUND_CONVERSATION_KEY,
  deleteConversation,
  getAIHealth,
  getMessages,
  listConversations,
  resetConversation,
  sendMessage,
} from "@/lib/aiClient";
import type { AIHealth, ChatResponse, Conversation, Message, ResponseMode } from "@/types/ai";

const STORAGE_KEY = PLAYGROUND_CONVERSATION_KEY;
const MAX_INPUT = 2000;

function fromMessage(m: Message): ChatItem {
  return {
    key: m.id,
    role: m.role === "user" ? "user" : "assistant",
    content: m.content,
    latencyMs: m.latency_ms,
    completionTokens: m.completion_tokens,
    guardrailRules: m.finish_reason === "guardrail" ? ["unverified claim"] : undefined,
    truncated: m.finish_reason === "length_limit",
  };
}

function fromReply(r: ChatResponse): ChatItem {
  return {
    key: r.reply.id,
    role: "assistant",
    content: r.reply.content,
    latencyMs: r.latency.total_ms,
    firstTokenMs: r.latency.first_token_ms,
    completionTokens: r.usage?.completion_tokens ?? null,
    guardrailRules: r.guardrails.rules,
    truncated: r.guardrails.truncated,
    basedOn: r.knowledge?.sources.filter((s) => s.kind === "fact" && s.name).map((s) => s.name as string),
  };
}

export function Playground() {
  const [health, setHealth] = useState<AIHealth | null>(null);
  const [healthLoading, setHealthLoading] = useState(true);
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [mode, setMode] = useState<ResponseMode>("phone");
  const [items, setItems] = useState<ChatItem[]>([]);
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [showHistory, setShowHistory] = useState(false);
  const abortRef = useRef<AbortController | null>(null);
  const scrollRef = useRef<HTMLDivElement>(null);

  const active = conversations.find((c) => c.id === conversationId) ?? null;
  const activeMode: ResponseMode = active?.response_mode ?? mode;

  const refreshHealth = useCallback(async () => {
    setHealthLoading(true);
    try {
      setHealth(await getAIHealth());
    } catch {
      setHealth(null);
    } finally {
      setHealthLoading(false);
    }
  }, []);

  const refreshConversations = useCallback(async () => {
    try {
      setConversations((await listConversations()).items);
    } catch {
      /* list is secondary; chat errors are shown separately */
    }
  }, []);

  const openConversation = useCallback(async (id: string) => {
    setError(null);
    try {
      const { items: msgs } = await getMessages(id);
      setConversationId(id);
      setItems(msgs.filter((m) => m.role !== "system").map(fromMessage));
      localStorage.setItem(STORAGE_KEY, id);
    } catch (e) {
      if (e instanceof AIRequestError && e.status === 404) {
        localStorage.removeItem(STORAGE_KEY);
        setConversationId(null);
        setItems([]);
      } else {
        setError(e instanceof Error ? e.message : "Could not load the conversation.");
      }
    }
  }, []);

  useEffect(() => {
    void refreshHealth();
    void refreshConversations();
    const saved = localStorage.getItem(STORAGE_KEY);
    if (saved) void openConversation(saved);
    return () => abortRef.current?.abort();
  }, [refreshHealth, refreshConversations, openConversation]);

  useEffect(() => {
    scrollRef.current?.scrollTo({ top: scrollRef.current.scrollHeight });
  }, [items]);

  function newConversation() {
    abortRef.current?.abort();
    setConversationId(null);
    setItems([]);
    setError(null);
    setShowHistory(false);
    localStorage.removeItem(STORAGE_KEY);
  }

  async function clearConversation() {
    if (!conversationId) {
      setItems([]);
      return;
    }
    setError(null);
    try {
      await resetConversation(conversationId);
      setItems([]);
      void refreshConversations();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not clear the conversation.");
    }
  }

  async function removeConversation(id: string) {
    if (!window.confirm("Delete this conversation and all its messages?")) return;
    try {
      await deleteConversation(id);
      if (id === conversationId) newConversation();
      void refreshConversations();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not delete the conversation.");
    }
  }

  async function send() {
    const text = input.trim();
    if (!text || sending) return;
    setError(null);
    setSending(true);
    setInput("");
    const userKey = `local-user-${Date.now()}`;
    const replyKey = `local-reply-${Date.now()}`;
    setItems((prev) => [
      ...prev,
      { key: userKey, role: "user", content: text },
      { key: replyKey, role: "assistant", content: "", pending: true },
    ]);

    const controller = new AbortController();
    abortRef.current = controller;
    try {
      const result = await sendMessage({
        message: text,
        conversationId,
        mode,
        stream: health?.streaming_enabled ?? false,
        signal: controller.signal,
        onStart: (id) => {
          setConversationId(id);
          localStorage.setItem(STORAGE_KEY, id);
        },
        onDelta: (sentence) =>
          setItems((prev) =>
            prev.map((it) =>
              it.key === replyKey ? { ...it, content: it.content ? `${it.content} ${sentence}` : sentence } : it,
            ),
          ),
      });
      setConversationId(result.conversation_id);
      localStorage.setItem(STORAGE_KEY, result.conversation_id);
      setItems((prev) =>
        prev.map((it) =>
          it.key === replyKey ? fromReply(result) : it.key === userKey ? { ...it, key: result.user_message.id } : it,
        ),
      );
      void refreshConversations();
      if (!health?.model_loaded) void refreshHealth();
    } catch (e) {
      if (e instanceof DOMException && e.name === "AbortError") return;
      // Nothing was stored server-side: remove the optimistic bubbles and restore the text.
      setItems((prev) => prev.filter((it) => it.key !== userKey && it.key !== replyKey));
      setInput(text);
      setError(e instanceof Error ? e.message : "Something went wrong.");
      if (e instanceof AIRequestError && ["llm_unavailable", "model_not_available"].includes(e.code)) {
        void refreshHealth();
      }
    } finally {
      setSending(false);
    }
  }

  const historyPanel = (
    <ConversationList
      conversations={conversations}
      activeId={conversationId}
      disabled={sending}
      onSelect={(id) => {
        setShowHistory(false);
        void openConversation(id);
      }}
      onDelete={(id) => void removeConversation(id)}
    />
  );

  return (
    <div className="flex flex-col gap-4 lg:h-[calc(100vh-12rem)] lg:flex-row">
      {/* History (desktop) */}
      <aside className="hidden w-64 shrink-0 flex-col overflow-hidden rounded-lg border border-slate-200 bg-surface lg:flex">
        <div className="border-b border-slate-200 px-3 py-3">
          <button
            type="button"
            onClick={newConversation}
            disabled={sending}
            className="inline-flex w-full items-center justify-center gap-2 rounded-md bg-brand-600 px-3 py-2 text-sm font-medium text-white hover:bg-brand-500 disabled:opacity-50"
          >
            <Icon name="plus" className="h-4 w-4" />
            New conversation
          </button>
        </div>
        <div className="flex-1 overflow-y-auto">{historyPanel}</div>
      </aside>

      {/* Chat */}
      <section className="flex min-h-[70vh] flex-1 flex-col overflow-hidden rounded-lg border border-slate-200 bg-surface lg:min-h-0">
        <header className="flex flex-col gap-3 border-b border-slate-200 px-4 py-3 sm:flex-row sm:items-center sm:justify-between">
          <ModelStatus health={health} loading={healthLoading} />
          <div className="flex flex-wrap items-center gap-2">
            <div className="inline-flex rounded-md border border-slate-200 p-0.5 text-xs" role="group" aria-label="Response mode">
              {(["phone", "chat"] as const).map((m) => (
                <button
                  key={m}
                  type="button"
                  disabled={!!conversationId || sending}
                  onClick={() => setMode(m)}
                  title={conversationId ? "The mode is fixed once a conversation starts" : undefined}
                  className={`rounded px-2.5 py-1 font-medium capitalize disabled:cursor-not-allowed ${
                    activeMode === m ? "bg-brand-600 text-white" : "text-slate-600 hover:bg-slate-100"
                  }`}
                >
                  {m === "phone" ? "Phone call" : "Text chat"}
                </button>
              ))}
            </div>
            <button
              type="button"
              onClick={() => void clearConversation()}
              disabled={sending || items.length === 0}
              className="rounded-md border border-slate-200 px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
            >
              Clear
            </button>
            <button
              type="button"
              onClick={newConversation}
              disabled={sending}
              className="rounded-md border border-slate-200 px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50 lg:hidden"
            >
              New
            </button>
            <button
              type="button"
              onClick={() => setShowHistory((v) => !v)}
              className="rounded-md border border-slate-200 px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50 lg:hidden"
              aria-expanded={showHistory}
            >
              History
            </button>
            <button
              type="button"
              onClick={() => void refreshHealth()}
              className="rounded-md p-1.5 text-slate-500 hover:bg-slate-100"
              aria-label="Refresh model status"
            >
              <Icon name="refresh" className="h-4 w-4" />
            </button>
          </div>
        </header>

        {showHistory && <div className="max-h-64 overflow-y-auto border-b border-slate-200 lg:hidden">{historyPanel}</div>}

        <div ref={scrollRef} className="flex-1 space-y-4 overflow-y-auto bg-slate-50 p-4" aria-live="polite">
          {items.length === 0 ? (
            <div className="mx-auto max-w-md py-12 text-center">
              <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-full bg-surface text-slate-500 ring-1 ring-slate-200">
                <Icon name="chat" className="h-6 w-6" />
              </div>
              <h2 className="mt-4 text-base font-semibold text-slate-900">Talk to the AI sales assistant</h2>
              <p className="mt-2 text-sm text-slate-600">
                Type what a customer would say. In phone-call mode replies are short and plain, ready to be
                spoken. Prices and product details come from your product catalogue; if something is not in it,
                the assistant says so instead of guessing.
              </p>
            </div>
          ) : (
            items.map((item) => <ChatMessageBubble key={item.key} item={item} />)
          )}
        </div>

        {error && (
          <div role="alert" data-testid="chat-error" className="flex items-start justify-between gap-3 border-t border-red-200 bg-red-50 px-4 py-2 text-sm text-red-700">
            <span>{error}</span>
            <button type="button" onClick={() => setError(null)} aria-label="Dismiss error" className="shrink-0">
              <Icon name="close" className="h-4 w-4" />
            </button>
          </div>
        )}

        <ChatComposer value={input} onChange={setInput} onSend={() => void send()} disabled={sending} maxLength={MAX_INPUT} />
      </section>
    </div>
  );
}
