import { useEffect, useState } from "react";
import { api } from "../../api/client";
import { useShell } from "../../shell/tabs";
import { AssistantScreen } from "../AssistantScreen";
import { FeedbackButton } from "../feedback/FeedbackButton";

/** Asistentul plutitor, disponibil pe orice pagină (Gemini sau Claude, după cheia configurată). */
export function AssistantDock() {
  const { orgId } = useShell();
  const [open, setOpen] = useState(false);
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

  if (!orgId) return null;
  return (
    <div style={{ position: "fixed", right: 16, bottom: 16, zIndex: 50 }}>
      {open && (
        <div
          style={{
            width: 400,
            maxWidth: "90vw",
            background: "var(--bg, #fff)",
            border: "1px solid #bbb",
            boxShadow: "0 4px 18px rgba(0,0,0,.18)",
            padding: 10,
            marginBottom: 8,
          }}
        >
          <div className="bar" style={{ justifyContent: "space-between" }}>
            <span className="muted">
              {status
                ? status.ready
                  ? `Motor: ${status.engine}`
                  : "Asistentul nu are cheie (GEMINI_API_KEY)"
                : "…"}
              {status && ` · documente: ${status.document_reader}`}
            </span>
            <button
              className="b"
              aria-label="Închide asistentul"
              onClick={() => setOpen(false)}
            >
              ×
            </button>
          </div>
          <AssistantScreen compact />
        </div>
      )}
      {!open && (
        <>
          <FeedbackButton />
          <button
            className="b primary"
            onClick={() => setOpen(true)}
            aria-label="Deschide asistentul"
          >
            Asistent
          </button>
        </>
      )}
    </div>
  );
}
