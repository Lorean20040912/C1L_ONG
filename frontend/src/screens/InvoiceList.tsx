import { useCallback, useEffect, useState } from "react";
import { api } from "../api/client";
import type { InvoiceListItem } from "../api/types";
import { onDocumentsChanged } from "../lib/events";
import { day, money } from "../lib/format";
import { newId, useShell } from "../shell/tabs";
import { StatusIcon } from "./StatusIcon";
import { ColumnChooser } from "./l8/ColumnChooser";
import { useColumnPrefs, type ColumnDef } from "./l8/useColumnPrefs";

const COLUMNS: ColumnDef[] = [
  { key: "number", label: "Număr" },
  { key: "date", label: "Data" },
  { key: "counterparty", label: "Contrapartidă" },
  { key: "amount", label: "Suma, lei" },
];

export function InvoiceList() {
  const { orgId, openTab } = useShell();
  const [rows, setRows] = useState<InvoiceListItem[] | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [error, setError] = useState<string | null>(null);
  const cols = useColumnPrefs(orgId, "invoice-list", COLUMNS);

  const load = useCallback(() => {
    setError(null);
    api<InvoiceListItem[]>(`/organizations/${orgId}/invoices`)
      .then(setRows)
      .catch((e: Error) => setError(e.message));
  }, [orgId]);

  useEffect(load, [load]);
  useEffect(() => onDocumentsChanged("invoices", load), [load]);

  const create = (copyFrom?: string) =>
    openTab({
      id: newId("invoice"),
      title: copyFrom ? "Factură primită (copie)" : "Factură primită (nouă)",
      kind: "invoice",
      ...(copyFrom ? { params: { copyFrom } } : {}),
    });
  const open = (r: InvoiceListItem) =>
    openTab({
      id: `invoice:${r.document_id}`,
      title: `Factură primită ${r.doc_number ?? ""}`,
      kind: "invoice",
      params: { documentId: r.document_id },
    });
  const sel = rows?.find((x) => x.document_id === selected) ?? null;
  const act = (fn: () => Promise<unknown>) => {
    setError(null);
    fn()
      .then(load)
      .catch((e: Error) => setError(e.message));
  };
  // factură greșită: întâi se anulează înregistrarea, apoi se marchează pentru ștergere (ca în 1C)
  const unpost = () =>
    sel &&
    act(() =>
      api(`/organizations/${orgId}/invoices/${sel.document_id}/unpost`, {
        method: "POST",
      }),
    );
  const toggleDelete = () =>
    sel &&
    (sel.deletion_mark ||
      window.confirm(
        `Marcați pentru ștergere factura ${sel.doc_number ?? ""}?`,
      )) &&
    act(() =>
      api(
        `/organizations/${orgId}/documents/${sel.document_id}/deletion-mark`,
        {
          method: "POST",
          body: { mark: !sel.deletion_mark },
        },
      ),
    );
  const dtkt = () => {
    const r = rows?.find((x) => x.document_id === selected);
    if (r)
      openTab({
        id: `dtkt:${r.document_id}`,
        title: `Dt/Kt: ${r.doc_number ?? ""}`,
        kind: "dtkt",
        params: { route: "invoices", documentId: r.document_id },
      });
  };

  const q = search.trim().toLowerCase();
  const visible = (rows ?? []).filter(
    (r) =>
      !q || `${r.doc_number} ${r.counterparty_name}`.toLowerCase().includes(q),
  );

  return (
    <div
      onKeyDown={(e) => {
        if (e.key === "Insert") {
          e.preventDefault(); // altfel și tasta globală deschide încă o filă
          create();
        }
      }}
    >
      <h1>Facturi primite</h1>
      <div className="bar">
        <button className="b primary" onClick={() => create()}>
          Creare
        </button>
        <button
          className="b"
          onClick={() => selected && create(selected)}
          disabled={!selected}
          title="Factură nouă după cea selectată (F9)"
        >
          Copiază (F9)
        </button>
        <button className="b" onClick={unpost} disabled={!sel?.is_posted}>
          Anulează înregistrarea
        </button>
        <button
          className="b"
          onClick={toggleDelete}
          disabled={!sel || !!sel.is_posted}
        >
          {sel?.deletion_mark
            ? "Scoate marcajul de ștergere"
            : "Marchează pentru ștergere"}
        </button>
        <button className="b" onClick={dtkt} disabled={!selected}>
          Dt/Kt
        </button>
        <button className="b" onClick={load}>
          Actualizează
        </button>
        <span className="sp" />
        <ColumnChooser prefs={cols} />
        <input
          className="b"
          placeholder="Filtru"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          aria-label="Căutare în listă"
        />
      </div>
      {error && <div className="error">{error}</div>}
      {rows === null && !error && <p className="muted">Se încarcă…</p>}
      {rows && (
        <table className="grid">
          <thead>
            <tr>
              <th style={{ width: 24 }} />
              {cols.visible.map((c) => (
                <th
                  key={c.key}
                  className={c.key === "amount" ? "num" : undefined}
                >
                  {c.label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {visible.map((r) => (
              <tr
                key={r.document_id}
                data-doc={r.document_id}
                data-base="invoice"
                className={selected === r.document_id ? "sel" : ""}
                tabIndex={0}
                onClick={() => setSelected(r.document_id)}
                onDoubleClick={() => open(r)}
                onKeyDown={(e) => e.key === "Enter" && open(r)}
              >
                <td>
                  <StatusIcon posted={r.is_posted} deleted={r.deletion_mark} />
                </td>
                {cols.visible.map((c) =>
                  c.key === "number" ? (
                    <td key={c.key}>
                      {[r.series, r.doc_number].filter(Boolean).join(" ")}
                    </td>
                  ) : c.key === "date" ? (
                    <td key={c.key}>{day(r.doc_date)}</td>
                  ) : c.key === "counterparty" ? (
                    <td key={c.key}>{r.counterparty_name}</td>
                  ) : (
                    <td key={c.key} className="num">
                      {money(r.total_amount)}
                    </td>
                  ),
                )}
              </tr>
            ))}
            {visible.length === 0 && (
              <tr>
                <td colSpan={cols.visible.length + 1} className="muted">
                  Nu sunt facturi. Apăsați „Creare” sau Insert.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      )}
      <p className="footer-note">
        Dublu clic deschide documentul · <span className="kbd">Insert</span>{" "}
        document nou · <span className="kbd">Esc</span> închide fila
      </p>
    </div>
  );
}
