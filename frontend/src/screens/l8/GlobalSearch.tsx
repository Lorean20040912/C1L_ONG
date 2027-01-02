import { useEffect, useRef, useState } from "react";
import { api } from "../../api/client";
import { normalize } from "../../shell/reportsCatalog";
import { SCREEN_LINKS, tabForLink, useShell, type Tab } from "../../shell/tabs";
import { useProfile } from "../../shell/profile";

/** ecranele aplicației după nume (și cele scoase din meniu, ex. „Copie de rezervă”), fără diacritice */
function screens(q: string, visible: (t: string) => boolean): string[] {
  const words = normalize(q).split(/\s+/).filter(Boolean);
  return Object.keys(SCREEN_LINKS)
    .filter(
      (t) =>
        SCREEN_LINKS[t] !== "manual" &&
        visible(t) &&
        words.every((w) => normalize(t).includes(w)),
    )
    .slice(0, 8);
}

interface Hit {
  kind: string;
  group: string;
  id: string;
  title: string;
  subtitle: string | null;
  doc_type?: string | null;
}

function tabFor(h: Hit): Tab {
  switch (h.kind) {
    case "documents":
      if (h.doc_type === "payment_order")
        return {
          id: `payment:${h.id}`,
          title: h.title,
          kind: "payment",
          params: { documentId: h.id },
        };
      return {
        id: `invoice:${h.id}`,
        title: h.title,
        kind: "invoice",
        params: { documentId: h.id },
      };
    case "accounts":
      return {
        id: `account-card:${h.id}`,
        title: `Fișa ${h.title.split(" ")[0]}`,
        kind: "account-card",
        params: { accountId: h.id },
      };
    case "grants":
      return { id: "grants", title: "Proiecte / granturi", kind: "grants" };
    case "persons":
      return { id: "persons", title: "Persoane fizice", kind: "persons" };
    case "stock_items":
      return { id: "stock-docs", title: "Acte de stoc", kind: "stock-docs" };
    default:
      return {
        id: "counterparties",
        title: "Contrapartide",
        kind: "counterparties",
      };
  }
}

/** Căutare globală (Ctrl+K / Ctrl+F): contrapartide, conturi, documente, proiecte, persoane, materiale. */
export function GlobalSearch() {
  const { orgId, openTab } = useShell();
  const { screenVisible } = useProfile();
  const [q, setQ] = useState("");
  const [hits, setHits] = useState<Hit[]>([]);
  const [open, setOpen] = useState(false);
  const input = useRef<HTMLInputElement>(null);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && (e.key === "k" || e.key === "f")) {
        e.preventDefault();
        input.current?.focus();
      }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, []);

  useEffect(() => {
    if (q.trim().length < 2) {
      setHits([]);
      return;
    }
    const t = setTimeout(() => {
      api<Hit[]>(
        `/organizations/${orgId}/search?q=${encodeURIComponent(q.trim())}`,
      )
        .then(setHits)
        .catch(() => setHits([]));
    }, 250);
    return () => clearTimeout(t);
  }, [q, orgId]);

  const found = q.trim().length >= 2 ? screens(q, screenVisible) : [];
  const groups = hits.reduce<Record<string, Hit[]>>(
    (acc, h) => ((acc[h.group] ??= []).push(h), acc),
    {},
  );
  return (
    <div className="search" style={{ position: "relative" }}>
      <input
        ref={input}
        placeholder="Căutare (Ctrl+K)"
        aria-label="Căutare globală"
        value={q}
        onChange={(e) => {
          setQ(e.target.value);
          setOpen(true);
        }}
        onFocus={() => setOpen(true)}
        onBlur={() => setTimeout(() => setOpen(false), 150)}
        onKeyDown={(e) =>
          e.key === "Escape" && (e.stopPropagation(), setOpen(false))
        }
      />
      {open && q.trim().length >= 2 && (
        <div
          role="listbox"
          style={{
            position: "absolute",
            top: "100%",
            left: 0,
            minWidth: 340,
            maxHeight: 420,
            overflow: "auto",
            background: "#fff",
            border: "1px solid var(--border)",
            zIndex: 50,
            boxShadow: "0 4px 12px rgba(0,0,0,.15)",
          }}
        >
          {hits.length === 0 && found.length === 0 && (
            <div style={{ padding: 8 }} className="muted">
              Niciun rezultat.
            </div>
          )}
          {found.length > 0 && (
            <div>
              <div
                style={{
                  padding: "4px 8px",
                  fontWeight: 600,
                  background: "#f3f3f3",
                }}
              >
                Ecrane
              </div>
              {found.map((t) => (
                <div
                  key={t}
                  role="option"
                  aria-selected={false}
                  style={{ padding: "4px 8px", cursor: "pointer" }}
                  onMouseDown={() => {
                    openTab(tabForLink(t, "cautare"));
                    setOpen(false);
                    setQ("");
                  }}
                >
                  {t}
                </div>
              ))}
            </div>
          )}
          {Object.entries(groups).map(([g, items]) => (
            <div key={g}>
              <div
                style={{
                  padding: "4px 8px",
                  fontWeight: 600,
                  background: "#f3f3f3",
                }}
              >
                {g}
              </div>
              {items.map((h) => (
                <div
                  key={h.kind + h.id}
                  role="option"
                  aria-selected={false}
                  style={{ padding: "4px 8px", cursor: "pointer" }}
                  onMouseDown={() => {
                    openTab(tabFor(h));
                    setOpen(false);
                    setQ("");
                  }}
                >
                  {h.title}{" "}
                  {h.subtitle && <span className="hint">· {h.subtitle}</span>}
                </div>
              ))}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
