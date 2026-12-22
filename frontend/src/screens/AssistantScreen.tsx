import { useEffect, useRef, useState } from "react";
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

const EXAMPLES = [
  "Care este soldul contului 242 la sfârșitul lunii?",
  "În factura 7001 pune cantitatea 20 la rândul 1",
  "Fă butoanele verzi și literele mai mari",
  "Caută ce e nou la impozite pentru 2027",
];

/** Chatul asistentului AI: citește datele organizației și propune modificări; nimic nu se aplică fără „Aplică”. */
export function AssistantScreen({ compact = false }: { compact?: boolean }) {
  const { orgId } = useShell();
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [messages, setMessages] = useState<Message[]>([]);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const end = useRef<HTMLDivElement>(null);
  const base = `/organizations/${orgId}/assistant`;

  useEffect(() => {
    end.current?.scrollIntoView?.({ block: "end" });
  }, [messages]);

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
            content: "✓ " + r.done,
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
        { id: -Date.now(), role: "user", content, tool_calls: null },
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
      setMessages((m) => m.filter((x) => x.id >= 0));
      setText(content);
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      {!compact && <h1>Asistent AI</h1>}
      {!compact && (
        <p className="muted">
          Răspunde din datele organizației, cu drepturile dumneavoastră. Poate
          propune modificări (factură, setări, cote, aspectul interfeței) și
          caută noutăți fiscale pe internet; o modificare se face doar când
          apăsați „Aplică”.
        </p>
      )}
      <div
        style={{
          minHeight: compact ? 160 : 240,
          maxHeight: compact ? "45vh" : "55vh",
          overflowY: "auto",
          border: "1px solid #ccc",
          padding: 8,
        }}
      >
        {messages.length === 0 && (
          <div className="muted">
            Întrebați sau cereți, de ex.:
            <div className="quick" style={{ marginTop: 6 }}>
              {EXAMPLES.map((e) => (
                <button
                  key={e}
                  className="b"
                  disabled={busy}
                  onClick={() => send(e)}
                >
                  {e}
                </button>
              ))}
            </div>
          </div>
        )}
        {messages.map((m) => (
          <div key={m.id} style={{ marginBottom: 8 }}>
            <p
              style={{
                whiteSpace: "pre-wrap",
                fontWeight: m.role === "user" ? 600 : 400,
                margin: "4px 0",
              }}
              className={m.role === "system" ? "ok" : undefined}
            >
              {m.role === "user"
                ? "Dvs.: "
                : m.role === "system"
                  ? ""
                  : "Asistent: "}
              {m.content}
              {m.tool_calls && m.tool_calls.some((t) => !t.action) && (
                <span className="muted">
                  {" "}
                  (consultat:{" "}
                  {[
                    ...new Set(
                      m.tool_calls
                        .filter((t) => !t.action)
                        .map((t) => TOOL_RO[t.name] ?? t.name),
                    ),
                  ].join(", ")}
                  )
                </span>
              )}
            </p>
            {m.tool_calls
              ?.filter((t) => t.action)
              .map((t) => {
                const a = t.action!;
                return (
                  <div key={a.id} className="hint keep">
                    <b>Propunere:</b> {a.summary}{" "}
                    {a.status === "pending" ? (
                      <>
                        <button
                          className="b primary"
                          disabled={busy}
                          onClick={() => decide(m, a, "apply")}
                        >
                          Aplică
                        </button>{" "}
                        <button
                          className="b"
                          disabled={busy}
                          onClick={() => decide(m, a, "reject")}
                        >
                          Renunță
                        </button>
                      </>
                    ) : (
                      <span className="muted">
                        — {a.status === "applied" ? "aplicată" : "refuzată"}
                      </span>
                    )}
                  </div>
                );
              })}
          </div>
        ))}
        <div ref={end} />
      </div>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      <div className="bar">
        <input
          className="b"
          style={{ flex: 1 }}
          aria-label="Mesaj"
          value={text}
          maxLength={4000}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && send()}
        />
        <button
          className="b primary"
          disabled={busy || !text.trim()}
          onClick={() => send()}
        >
          {busy ? "Se gândește…" : "Trimite"}
        </button>
      </div>
    </>
  );
}
