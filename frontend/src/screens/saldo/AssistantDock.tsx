import { useEffect, useRef, useState } from "react";
import { api } from "../../api/client";
import { useShell } from "../../shell/tabs";
import { AssistantScreen } from "../AssistantScreen";
import { FeedbackButton } from "../feedback/FeedbackButton";

/** Asistentul plutitor, disponibil pe orice pagină (Gemini sau Claude, după cheia configurată). */
export function AssistantDock() {
  const { orgId, openTab } = useShell();
  const [open, setOpen] = useState(false);
  const [wide, setWide] = useState(false);
  const reset = useRef<() => void>(() => {});
  const [status, setStatus] = useState<{
    ready: boolean;
    engine: string | null;
    document_reader: string;
  } | null>(null);

  useEffect(() => {
    if (!open || !orgId) return;
    api<typeof status>(`/organizations/${orgId}/assistant/status`)
      .then(setStatus)
      .catch(() => setStatus(null));
  }, [open, orgId]);

  useEffect(() => {
    if (!open) return;
    const esc = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    window.addEventListener("keydown", esc);
    return () => window.removeEventListener("keydown", esc);
  }, [open]);

  if (!orgId) return null;
  return (
    <div className="ai-dock">
      {open && (
        <div className={`ai-panel ${wide ? "wide" : ""}`} role="dialog">
          <div className="ai-head">
            <span className="ai-avatar" aria-hidden>
              ✦
            </span>
            <div className="ai-head-t">
              <b>Asistent</b>
              <span
                className={`ai-state ${status?.ready ? "on" : status ? "off" : ""}`}
              >
                {status
                  ? status.ready
                    ? `online · ${status.engine}`
                    : "fără cheie AI (GEMINI_API_KEY)"
                  : "se conectează…"}
              </span>
            </div>
            <button
              className="ai-icon"
              title="Conversație nouă"
              aria-label="Conversație nouă"
              onClick={() => reset.current()}
            >
              ＋
            </button>
            <button
              className="ai-icon"
              title={wide ? "Mai îngust" : "Mai lat"}
              aria-label={wide ? "Mai îngust" : "Mai lat"}
              onClick={() => setWide((w) => !w)}
            >
              {wide ? "⇥" : "⇤"}
            </button>
            <button
              className="ai-icon"
              title="Deschide în filă"
              aria-label="Deschide în filă"
              onClick={() => {
                setOpen(false);
                openTab({
                  id: "assistant",
                  title: "Asistent",
                  kind: "assistant",
                });
              }}
            >
              ⤢
            </button>
            <button
              className="ai-icon"
              aria-label="Închide asistentul"
              title="Închide (Esc)"
              onClick={() => setOpen(false)}
            >
              ×
            </button>
          </div>
          <AssistantScreen
            compact
            onNew={(r) => {
              reset.current = r;
            }}
          />
        </div>
      )}
      {!open && (
        <>
          <FeedbackButton />
          <button
            className="ai-fab"
            onClick={() => setOpen(true)}
            aria-label="Deschide asistentul"
          >
            <span aria-hidden>✦</span> Asistent
          </button>
        </>
      )}
    </div>
  );
}
