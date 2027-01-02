import { useState } from "react";
import type { useColumnPrefs } from "./useColumnPrefs";

/** „Setări listă”: ordinea și vizibilitatea coloanelor, salvate pe utilizator. */
export function ColumnChooser({ prefs }: { prefs: ReturnType<typeof useColumnPrefs> }) {
  const [open, setOpen] = useState(false);
  return (
    <span style={{ position: "relative" }}>
      <button className="b" onClick={() => setOpen((o) => !o)} aria-expanded={open} title="Ordinea și coloanele afișate (salvate pentru dvs.)">
        ⚙ Coloane
      </button>
      {open && (
        <div className="card" style={{ position: "absolute", zIndex: 20, right: 0, background: "#fff", border: "1px solid var(--border)", padding: 8, minWidth: 240 }}>
          {prefs.order.map((k) => (
            <div key={k} className="bar" style={{ gap: 4 }}>
              <label style={{ flex: 1 }}>
                <input type="checkbox" checked={!prefs.hidden.includes(k)} onChange={() => prefs.toggle(k)} /> {prefs.byKey.get(k)?.label}
              </label>
              <button className="b" onClick={() => prefs.move(k, -1)} aria-label="Mai sus">
                ↑
              </button>
              <button className="b" onClick={() => prefs.move(k, 1)} aria-label="Mai jos">
                ↓
              </button>
            </div>
          ))}
          <button className="link" onClick={prefs.reset}>
            Restabilește implicit
          </button>
        </div>
      )}
    </span>
  );
}
