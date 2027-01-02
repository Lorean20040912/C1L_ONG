import { useEffect, useRef, useState, type ReactNode } from "react";
import { api } from "../api/client";
import { notifyDocumentsChanged } from "../lib/events";
import { applyUi, type UiPrefs } from "../lib/uiPrefs";
import { useShell } from "../shell/tabs";

interface Action {
  id: number;
  summary: string;
  status: "pending" | "applied" | "rejected";
}
interface Message {
  id: number;
  role: string;
  content: string | null;
  tool_calls: { name: string; action?: Action }[] | null;
}

const TOOL_RO: Record<string, string> = {
  list_accounts: "planul de conturi",
  get_trial_balance: "balanța",
  find_documents: "documente",
  get_document_entries: "înregistrări",
  explain_posting_rules: "reguli",
  get_invoice: "factura",
  list_tax_rates: "cote fiscale",
  get_settings: "setări",
  list_fiscal_news: "noutăți fiscale",
  search_fiscal_news: "căutare pe internet",
};

const TOPICS: { icon: string; title: string; asks: string[] }[] = [
  {
    icon: "📊",
    title: "Întreabă",
    asks: [
      "Care este soldul contului 242.1 la sfârșitul lunii?",
      "Ce facturi de la furnizori nu sunt achitate?",
      "Explică formula Dt 534.4 Kt 521.1",
    ],
  },
  {
    icon: "✏️",
    title: "Modifică",
    asks: [
      "În factura 7001 pune cantitatea 20 la rândul 1",
      "Fă butoanele verzi și literele mai mari",
    ],
  },
  {
    icon: "📰",
    title: "Noutăți",
    asks: ["Caută ce e nou la impozite pentru 2027"],
  },
];

/** Textul răspunsului: **îngroșat**, `cod`, liste cu „-” / „1.”, rânduri noi. */
function Rich({ text }: { text: string }) {
  const inline = (s: string, k: number): ReactNode[] =>
    s
      .split(/(\*\*[^*]+\*\*|`[^`]+`)/g)
      .map((p, i) =>
        p.startsWith("**") && p.endsWith("**") ? (
          <b key={`${k}-${i}`}>{p.slice(2, -2)}</b>
        ) : p.startsWith("`") && p.endsWith("`") ? (
          <code key={`${k}-${i}`}>{p.slice(1, -1)}</code>
        ) : (
          p
        ),
      );
  const out: ReactNode[] = [];
  let list: ReactNode[] = [];
  const flush = () => {
    if (list.length) out.push(<ul key={`l${out.length}`}>{list}</ul>);
    list = [];
  };
  text.split("\n").forEach((line, i) => {
    const m = line.match(/^\s*(?:[-*•]|\d+[.)])\s+(.*)$/);
    if (m) {
      list.push(<li key={i}>{inline(m[1], i)}</li>);
      return;
    }
    flush();
    if (line.trim()) out.push(<p key={i}>{inline(line, i)}</p>);
  });
  flush();
  return <>{out}</>;
}

/** Chatul asistentului AI: citește datele organizației și propune modificări; nimic nu se aplică fără „Aplică”. */
export function AssistantScreen({
  compact = false,
  onNew,
  conversation,
  onConversation,
}: {
  compact?: boolean;
  onNew?: (reset: () => void) => void;
  /** conversația de continuat (deschisă din asistentul plutitor) */
  conversation?: string;
  onConversation?: (id: string | null) => void;
}) {
  const { orgId } = useShell();
  const [conversationId, setConversationIdState] = useState<string | null>(
    conversation ?? null,
  );
  const setConversationId = (id: string | null) => {
    setConversationIdState(id);
    onConversation?.(id);
  };
  const [messages, setMessages] = useState<Message[]>([]);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState<number | null>(null);
  const end = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLTextAreaElement>(null);
  const base = `/organizations/${orgId}/assistant`;

  function reset() {
    setConversationId(null);
    setMessages([]);
    setError(null);
    setText("");
    input.current?.focus();
  }
  useEffect(() => {
    if (!conversation) return;
    api<Message[]>(`${base}/conversations/${conversation}/messages`)
      .then((list) =>
        setMessages(
          list.filter((m) => m.role === "user" || m.role === "assistant"),
        ),
      )
      .catch(() => setMessages([]));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [conversation]);

  useEffect(() => {
    onNew?.(reset);
    input.current?.focus();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    end.current?.scrollIntoView?.({ block: "end", behavior: "smooth" });
  }, [messages, busy]);

  useEffect(() => {
    const el = input.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = Math.min(el.scrollHeight, 140) + "px";
  }, [text]);

  async function decide(m: Message, a: Action, decision: "apply" | "reject") {
    setBusy(true);
    setError(null);
    try {
      const r = await api<{
        message: Message;
        done?: string;
        reload?: string;
        ui?: UiPrefs;
      }>(`${base}/messages/${m.id}/actions/${a.id}/${decision}`, {
        method: "POST",
      });
      setMessages((list) => list.map((x) => (x.id === m.id ? r.message : x)));
      if (r.reload === "ui") applyUi(r.ui ?? null);
      if (r.reload === "document") notifyDocumentsChanged("invoices");
      if (r.reload === "news")
        window.dispatchEvent(new CustomEvent("contahub:news"));
      if (r.done)
        setMessages((list) => [
          ...list,
          {
            id: -Date.now(),
            role: "system",
            content: r.done ?? "",
            tool_calls: null,
          },
        ]);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function send(preset?: string) {
    const content = (preset ?? text).trim();
    if (!content || busy) return;
    setBusy(true);
    setError(null);
    const tempId = -Date.now();
    try {
      let id = conversationId;
      if (!id) {
        id = (
          await api<{ id: string }>(`${base}/conversations`, {
            method: "POST",
            body: {},
          })
        ).id;
        setConversationId(id);
      }
      setMessages((m) => [
        ...m,
        { id: tempId, role: "user", content, tool_calls: null },
      ]);
      setText("");
      const answer = await api<Message>(
        `${base}/conversations/${id}/messages`,
        {
          method: "POST",
          body: { content, context: { screen: "assistant" } },
        },
      );
      setMessages((m) => [...m, answer]);
    } catch (e) {
      setMessages((m) => m.filter((x) => x.id !== tempId));
      setText(content);
      setError((e as Error).message);
    } finally {
      setBusy(false);
      input.current?.focus();
    }
  }

  function copy(m: Message) {
    void navigator.clipboard?.writeText(m.content ?? "");
    setCopied(m.id);
    setTimeout(() => setCopied(null), 1500);
  }

  return (
    <div className={`ai ${compact ? "ai-compact" : "ai-full"}`}>
      {!compact && (
        <div className="ai-hero">
          <span className="ai-avatar big" aria-hidden>
            ✦
          </span>
          <div>
            <h1>Asistentul contabil</h1>
            <p className="muted">
              Răspunde din datele organizației, cu drepturile dvs. Poate propune
              modificări — nimic nu se schimbă până nu apăsați „Aplică”.
            </p>
          </div>
          {messages.length > 0 && (
            <button className="b" onClick={reset} title="Conversație nouă">
              ＋ Conversație nouă
            </button>
          )}
        </div>
      )}
      <div className="ai-log" aria-live="polite">
        {messages.length === 0 && (
          <div className="ai-welcome">
            <div className="ai-hello">
              <span className="ai-avatar" aria-hidden>
                ✦
              </span>
              <div>
                <b>Bună! Cu ce vă ajut azi?</b>
                <div className="muted">
                  Scrieți cu cuvintele dvs. sau alegeți un exemplu.
                </div>
              </div>
            </div>
            <div className="ai-topics">
              {TOPICS.map((t) => (
                <div key={t.title} className="ai-topic">
                  <div className="ai-topic-h">
                    <span aria-hidden>{t.icon}</span> {t.title}
                  </div>
                  {t.asks.map((q) => (
                    <button
                      key={q}
                      className="ai-chip"
                      disabled={busy}
                      onClick={() => send(q)}
                    >
                      {q}
                    </button>
                  ))}
                </div>
              ))}
            </div>
          </div>
        )}
        {messages.map((m) => {
          if (m.role === "system")
            return (
              <div key={m.id} className="ai-done">
                ✓ {m.content}
              </div>
            );
          const mine = m.role === "user";
          const looked = [
            ...new Set(
              (m.tool_calls ?? [])
                .filter((t) => !t.action)
                .map((t) => TOOL_RO[t.name] ?? t.name),
            ),
          ];
          return (
            <div key={m.id} className={`ai-row ${mine ? "me" : "bot"}`}>
              {!mine && (
                <span className="ai-avatar" aria-hidden>
                  ✦
                </span>
              )}
              <div className="ai-bubble">
                {mine ? m.content : <Rich text={m.content ?? ""} />}
                {looked.length > 0 && (
                  <div className="ai-looked">
                    {looked.map((l) => (
                      <span key={l} className="ai-tag">
                        🔎 {l}
                      </span>
                    ))}
                  </div>
                )}
                {m.tool_calls
                  ?.filter((t) => t.action)
                  .map((t) => {
                    const a = t.action!;
                    return (
                      <div key={a.id} className={`ai-proposal st-${a.status}`}>
                        <div className="ai-proposal-h">
                          {a.status === "pending"
                            ? "💡 Propunere"
                            : a.status === "applied"
                              ? "✓ Aplicată"
                              : "✕ Refuzată"}
                        </div>
                        <div>{a.summary}</div>
                        {a.status === "pending" && (
                          <div className="ai-proposal-b">
                            <button
                              className="b primary"
                              disabled={busy}
                              onClick={() => decide(m, a, "apply")}
                            >
                              ✓ Aplică
                            </button>
                            <button
                              className="b"
                              disabled={busy}
                              onClick={() => decide(m, a, "reject")}
                            >
                              Renunță
                            </button>
                          </div>
                        )}
                      </div>
                    );
                  })}
                {!mine && m.content && (
                  <button
                    className="ai-copy"
                    onClick={() => copy(m)}
                    title="Copiază răspunsul"
                  >
                    {copied === m.id ? "✓ copiat" : "⧉ copiază"}
                  </button>
                )}
              </div>
            </div>
          );
        })}
        {busy && (
          <div className="ai-row bot">
            <span className="ai-avatar" aria-hidden>
              ✦
            </span>
            <div className="ai-bubble ai-typing" aria-label="Se gândește">
              <i />
              <i />
              <i />
            </div>
          </div>
        )}
        {error && (
          <div className="ai-error" role="alert">
            <span>⚠ {error}</span>
            {text.trim() && !busy && (
              <button className="b" onClick={() => send()}>
                ↻ Încearcă din nou
              </button>
            )}
          </div>
        )}
        <div ref={end} />
      </div>
      <form
        className="ai-input"
        onSubmit={(e) => {
          e.preventDefault();
          void send();
        }}
      >
        <textarea
          ref={input}
          rows={1}
          aria-label="Mesaj"
          placeholder="Scrieți întrebarea…"
          title="Enter — trimite, Shift+Enter — rând nou"
          value={text}
          maxLength={4000}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              void send();
            }
          }}
        />
        <button
          type="submit"
          className="ai-send"
          disabled={busy || !text.trim()}
          aria-label="Trimite"
          title="Trimite"
        >
          ➤
        </button>
      </form>
    </div>
  );
}
