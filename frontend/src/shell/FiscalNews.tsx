import { useCallback, useEffect, useState } from "react";
import { api } from "../api/client";
import { day } from "../lib/format";

interface Rate {
  code: string;
  applies_to: string | null;
  value: string;
  valid_from: string;
  current: string | null;
}
interface News {
  id: string;
  title: string;
  summary: string;
  category: string | null;
  effective_from: string | null;
  source_url: string | null;
  source_title: string | null;
  proposed: Rate[];
}

const CAT: Record<string, string> = {
  tva: "TVA",
  salarii: "Salarii",
  impozit_venit: "Impozit pe venit",
  taxe_locale: "Taxe locale",
  raportare: "Raportare",
  contabilitate: "Contabilitate",
  altele: "Altele",
};

/** Noutăți fiscale: asistentul le caută pe internet, contabilul le citește și le acceptă (cotele intră în program). */
export function FiscalNews({
  orgId,
  canAccept,
}: {
  orgId: string;
  canAccept: boolean;
}) {
  const [items, setItems] = useState<News[] | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const base = `/organizations/${orgId}/legal-updates`;

  const load = useCallback(() => {
    api<News[]>(base)
      .then(setItems)
      .catch(() => setItems([]));
  }, [base]);
  useEffect(() => {
    load();
    const h = () => load();
    window.addEventListener("contahub:news", h);
    return () => window.removeEventListener("contahub:news", h);
  }, [load]);

  async function run(fn: () => Promise<string>) {
    setBusy(true);
    setMsg(null);
    try {
      setMsg(await fn());
      load();
    } catch (e) {
      setMsg((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const scan = () =>
    run(async () => {
      const r = await api<{ found: number; new: number }>(`${base}/scan`, {
        method: "POST",
        body: {},
      });
      return r.new
        ? `Am găsit ${r.new} noutăți noi.`
        : r.found
          ? "Nimic nou față de ce ați văzut deja."
          : "Nu am găsit noutăți.";
    });

  return (
    <div>
      <h2>
        Noutăți fiscale{" "}
        <button
          className="b"
          style={{ fontSize: 13 }}
          disabled={busy}
          onClick={scan}
          title="Asistentul caută pe internet (SFS, Monitorul Fiscal, MF, legis.md)"
        >
          {busy ? "Caut…" : "Caută noutăți"}
        </button>
      </h2>
      {msg && <p className="muted">{msg}</p>}
      {items?.length === 0 && (
        <p className="muted">
          Nicio noutate de citit. Apăsați „Caută noutăți” sau cereți
          asistentului.
        </p>
      )}
      {items?.map((n) => (
        <div className="card" key={n.id}>
          <button
            className="link"
            onClick={() => setOpen(open === n.id ? null : n.id)}
          >
            <b>{n.title}</b>
          </button>
          <div className="muted small">
            {n.category ? (CAT[n.category] ?? n.category) : ""}
            {n.effective_from ? ` · de la ${day(n.effective_from)}` : ""}
            {n.proposed.length > 0
              ? ` · ${n.proposed.length} cote de actualizat`
              : ""}
          </div>
          {open === n.id && (
            <>
              <p style={{ whiteSpace: "pre-wrap" }}>{n.summary}</p>
              {n.proposed.length > 0 && (
                <ul>
                  {n.proposed.map((p) => (
                    <li key={p.code + (p.applies_to ?? "")}>
                      {p.code}
                      {p.applies_to ? ` (${p.applies_to})` : ""}:{" "}
                      {p.current ?? "—"} → <b>{p.value}</b> de la{" "}
                      {day(p.valid_from)}
                    </li>
                  ))}
                </ul>
              )}
              {n.source_url && (
                <p className="small">
                  Sursa:{" "}
                  <a
                    href={n.source_url}
                    target="_blank"
                    rel="noreferrer noopener"
                  >
                    {n.source_title || n.source_url}
                  </a>{" "}
                  — verificați textul oficial înainte de a accepta.
                </p>
              )}
              <div className="bar">
                {canAccept && (
                  <button
                    className="b primary"
                    disabled={busy}
                    onClick={() =>
                      run(async () => {
                        const r = await api<{ applied: Rate[] }>(
                          `${base}/${n.id}/accept`,
                          { method: "POST" },
                        );
                        return r.applied.length
                          ? `Acceptat: ${r.applied.length} cote actualizate în program.`
                          : "Acceptat (informare).";
                      })
                    }
                  >
                    Am citit, accept
                  </button>
                )}
                <button
                  className="b"
                  disabled={busy}
                  onClick={() =>
                    run(
                      async () => (
                        await api(`${base}/${n.id}/dismiss`, {
                          method: "POST",
                        }),
                        "Ascuns."
                      ),
                    )
                  }
                >
                  Ignoră
                </button>
              </div>
            </>
          )}
        </div>
      ))}
    </div>
  );
}
