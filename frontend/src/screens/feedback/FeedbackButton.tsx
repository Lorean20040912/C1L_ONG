import { useState } from "react";
import { api } from "../../api/client";
import { useShell } from "../../shell/tabs";

/** „Raportează o problemă”: din orice ecran, cu numele ecranului completat singur. */
export function FeedbackButton() {
  const { orgId } = useShell();
  const [open, setOpen] = useState(false);
  const [kind, setKind] = useState("problem");
  const [text, setText] = useState("");
  const [screen, setScreen] = useState("");
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const start = () => {
    const h1 = document.querySelector("main [data-tab]:not([hidden]) h1");
    setScreen(h1?.textContent?.trim() ?? "");
    setMsg(null);
    setOpen(true);
  };
  const send = async () => {
    setBusy(true);
    try {
      await api(`/organizations/${orgId}/feedback`, {
        method: "POST",
        body: { kind, screen, text },
      });
      setText("");
      setMsg("Mulțumim! Observația a fost trimisă.");
      setTimeout(() => setOpen(false), 1200);
    } catch (e) {
      setMsg((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  if (!orgId) return null;
  return (
    <>
      {!open && (
        <button
          className="b"
          onClick={start}
          title="Raportează o problemă sau o idee"
          style={{ marginRight: 8 }}
        >
          Raportează o problemă
        </button>
      )}
      {open && (
        <div
          role="dialog"
          aria-label="Raportează o problemă"
          style={{
            position: "fixed",
            right: 16,
            bottom: 60,
            width: 380,
            maxWidth: "92vw",
            background: "#fff",
            border: "1px solid #bbb",
            boxShadow: "0 4px 18px rgba(0,0,0,.18)",
            padding: 12,
            zIndex: 60,
          }}
        >
          <div className="bar" style={{ justifyContent: "space-between" }}>
            <b>Raportează</b>
            <button
              className="b"
              aria-label="Închide"
              onClick={() => setOpen(false)}
            >
              ×
            </button>
          </div>
          <div className="bar">
            {[
              ["problem", "Problemă"],
              ["idea", "Idee"],
              ["question", "Întrebare"],
            ].map(([k, l]) => (
              <label key={k}>
                <input
                  type="radio"
                  name="fb-kind"
                  checked={kind === k}
                  onChange={() => setKind(k)}
                />{" "}
                {l}
              </label>
            ))}
          </div>
          <label style={{ display: "block" }}>
            Ecranul
            <input
              style={{ width: "100%" }}
              value={screen}
              onChange={(e) => setScreen(e.target.value)}
            />
          </label>
          <label style={{ display: "block", marginTop: 6 }}>
            Ce s-a întâmplat / ce ați vrea
            <textarea
              style={{ width: "100%", minHeight: 90 }}
              value={text}
              onChange={(e) => setText(e.target.value)}
              placeholder="Ex.: am apăsat „Înregistrează” la factura nr. 12 și a apărut eroarea …"
              autoFocus
            />
          </label>
          {msg && <div className="hint">{msg}</div>}
          <div className="bar">
            <button
              className="b primary"
              disabled={busy || text.trim().length < 3}
              onClick={send}
            >
              Trimite
            </button>
          </div>
        </div>
      )}
    </>
  );
}
