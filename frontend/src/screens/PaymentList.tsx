import { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "../api/client";
import { useCatalogs } from "../catalog/useCatalogs";
import { notifyDocumentsChanged, onDocumentsChanged } from "../lib/events";
import { day, money, today } from "../lib/format";
import { POSTING_ROLES, can, newId, tabForLink, useShell } from "../shell/tabs";
import { StatusIcon } from "./StatusIcon";

type Direction = "incoming" | "outgoing";

interface JournalRow {
  document_id: string;
  doc_number: string | null;
  doc_date: string | null;
  direction: Direction;
  receipt: string | null;
  payment: string | null;
  currency: string | null;
  counterparty_name: string | null;
  purpose: string | null;
  operation_label: string | null;
  debit_account: string | null;
  credit_account: string | null;
  is_posted: boolean;
  from_statement: boolean;
  source: "order" | "treasury";
  treasury_kind: string | null;
}

interface Journal {
  rows: JournalRow[];
  opening: string | null;
  receipts: string;
  payments: string;
  closing: string | null;
}

const monthStart = () => today().slice(0, 8) + "01";

/** Jurnalul băncii (ca „Банковские выписки” din 1C): toate încasările și plățile din cont, cu operațiunea și Dt / Kt. */
export function PaymentList({ direction: preset }: { direction?: Direction }) {
  const { orgId, role, openTab } = useShell();
  const { catalogs } = useCatalogs(orgId);
  const [data, setData] = useState<Journal | null>(null);
  const [from, setFrom] = useState(monthStart());
  const [to, setTo] = useState(today());
  const [bankId, setBankId] = useState("");
  const [direction, setDirection] = useState<string>(preset ?? "");
  const [q, setQ] = useState("");
  const [selected, setSelected] = useState<string | null>(null);
  const [checked, setChecked] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(null);
  const base = `/organizations/${orgId}/payment-orders`;

  useEffect(() => {
    if (!bankId && catalogs.bankAccounts.length)
      setBankId(
        (
          catalogs.bankAccounts.find((b) => b.currency === "MDL") ??
          catalogs.bankAccounts[0]
        ).id,
      );
  }, [catalogs.bankAccounts, bankId]);

  const load = useCallback(() => {
    setError(null);
    const p = new URLSearchParams();
    if (from) p.set("date_from", from);
    if (to) p.set("date_to", to);
    if (bankId) p.set("bank_account_id", bankId);
    if (direction) p.set("direction", direction);
    if (q.trim()) p.set("q", q.trim());
    api<Journal>(`${base}/journal?${p}`)
      .then((j) => {
        setData(j);
        setChecked(new Set());
      })
      .catch((e: Error) => setError(e.message));
  }, [base, from, to, bankId, direction, q]);

  useEffect(load, [load]);
  useEffect(() => onDocumentsChanged("payment-orders", load), [load]);
  useEffect(() => onDocumentsChanged("treasury", load), [load]);

  const rows = useMemo(() => data?.rows ?? [], [data]);
  const sel = rows.find((r) => r.document_id === selected);
  const title =
    preset === "incoming"
      ? "Încasări pe cont"
      : preset === "outgoing"
        ? "Plăți din cont"
        : "Bancă: încasări și plăți";

  const create = (d: Direction, copyFrom?: string) =>
    openTab({
      id: newId("payment"),
      title: copyFrom
        ? "Ordin de plată (copie)"
        : d === "incoming"
          ? "Încasare (nouă)"
          : "Plată (nouă)",
      kind: "payment",
      params: { direction: d, ...(copyFrom ? { copyFrom } : {}) },
    });
  const open = (r: JournalRow) =>
    r.source === "order"
      ? openTab({
          id: `payment:${r.document_id}`,
          title: `${r.direction === "incoming" ? "Încasare" : "Plată"} ${r.doc_number ?? ""}`,
          kind: "payment",
          params: { documentId: r.document_id },
        })
      : openTab({
          id: `tr:${r.document_id}`,
          title: `${r.operation_label ?? "Document"} ${r.doc_number ?? ""}`,
          kind: "treasury-doc",
          params: {
            kind: r.treasury_kind ?? "bank_payment",
            documentId: r.document_id,
          },
        });
  const copy = () =>
    sel && sel.source === "order" && create(sel.direction, sel.document_id);
  const dtkt = () =>
    sel &&
    openTab({
      id: `dtkt:${sel.document_id}`,
      title: `Dt/Kt: ${sel.doc_number ?? ""}`,
      kind: "dtkt",
      params: {
        route: sel.source === "order" ? "payment-orders" : "treasury/docs",
        documentId: sel.document_id,
      },
    });

  const targets = () =>
    checked.size
      ? rows.filter((r) => checked.has(r.document_id))
      : sel
        ? [sel]
        : [];
  const act = async (path: "post" | "unpost") => {
    const list = targets().filter((r) =>
      path === "post" ? !r.is_posted : r.is_posted,
    );
    if (!list.length) return;
    setBusy(true);
    setError(null);
    setInfo(null);
    const errors: string[] = [];
    for (const r of list) {
      const url =
        r.source === "order"
          ? `${base}/${r.document_id}/${path}`
          : `/organizations/${orgId}/treasury/docs/${r.document_id}/${path}`;
      try {
        await api(url, { method: "POST" });
      } catch (e) {
        errors.push(`${r.doc_number ?? ""}: ${(e as Error).message}`);
      }
    }
    setBusy(false);
    notifyDocumentsChanged("payment-orders");
    if (errors.length) setError(errors.join("\n"));
    setInfo(
      `${list.length - errors.length} din ${list.length} ${path === "post" ? "înregistrate" : "anulate"}.`,
    );
    load();
  };

  // document greșit: se anulează înregistrarea, apoi se șterge (marcaj de ștergere; dispare din listă)
  const remove = async () => {
    if (!sel || sel.is_posted) return;
    if (!window.confirm(`Ștergeți documentul ${sel.doc_number ?? ""}?`)) return;
    setError(null);
    setInfo(null);
    try {
      if (sel.source === "order")
        await api(
          `/organizations/${orgId}/documents/${sel.document_id}/deletion-mark`,
          {
            method: "POST",
            body: { mark: true },
          },
        );
      else
        await api(`/organizations/${orgId}/treasury/docs/${sel.document_id}`, {
          method: "DELETE",
        });
      setSelected(null);
      setInfo(`Documentul ${sel.doc_number ?? ""} a fost șters.`);
      notifyDocumentsChanged("payment-orders");
      load();
    } catch (e) {
      setError((e as Error).message);
    }
  };

  const allChecked =
    rows.length > 0 && rows.every((r) => checked.has(r.document_id));
  const toggle = (id: string) =>
    setChecked((s) => {
      const n = new Set(s);
      if (n.has(id)) n.delete(id);
      else n.add(id);
      return n;
    });
  const posting = can(role, POSTING_ROLES);

  return (
    <div
      onKeyDown={(e) => {
        if (e.key === "Insert") {
          e.preventDefault(); // altfel și tasta globală deschide încă o filă
          create(direction === "incoming" ? "incoming" : "outgoing");
        } else if (e.key === "F9") {
          e.preventDefault();
          copy();
        }
      }}
    >
      <h1>{title}</h1>
      <div className="bar">
        {posting && (
          <>
            <button className="b primary" onClick={() => create("incoming")}>
              + Încasare
            </button>
            <button className="b primary" onClick={() => create("outgoing")}>
              + Plată
            </button>
          </>
        )}
        <button className="b" onClick={() => sel && open(sel)} disabled={!sel}>
          Deschide
        </button>
        {posting && (
          <>
            <button
              className="b"
              onClick={copy}
              disabled={!sel || sel.source !== "order"}
              title="Document nou după cel selectat (F9)"
            >
              Copiază (F9)
            </button>
            <button
              className="b"
              onClick={() => act("post")}
              disabled={busy || (!sel && !checked.size)}
            >
              Înregistrează{checked.size ? ` (${checked.size})` : ""}
            </button>
            <button
              className="b"
              onClick={() => act("unpost")}
              disabled={busy || (!sel && !checked.size)}
            >
              Anulează înregistrarea
            </button>
            <button
              className="b"
              onClick={remove}
              disabled={busy || !sel || !!sel.is_posted}
              title="Doar documentele neînregistrate"
            >
              Șterge
            </button>
          </>
        )}
        <button className="b" onClick={dtkt} disabled={!sel}>
          Dt/Kt
        </button>
        <button
          className="b"
          onClick={() => openTab(tabForLink("Import extras bancar"))}
        >
          Import extras
        </button>
        <button
          className="b"
          onClick={() => openTab(tabForLink("Export ordine de plată"))}
        >
          Export în bancă
        </button>
        <button className="b" onClick={load}>
          Actualizează
        </button>
      </div>
      <div className="bar">
        <label>
          De la{" "}
          <input
            type="date"
            value={from}
            onChange={(e) => setFrom(e.target.value)}
          />
        </label>
        <label>
          până la{" "}
          <input
            type="date"
            value={to}
            onChange={(e) => setTo(e.target.value)}
          />
        </label>
        <select
          value={bankId}
          onChange={(e) => setBankId(e.target.value)}
          aria-label="Contul bancar"
        >
          <option value="">toate conturile</option>
          {catalogs.bankAccounts.map((b) => (
            <option key={b.id} value={b.id}>
              {b.bank_name ? `${b.bank_name} · ` : ""}
              {b.iban} ({b.currency})
            </option>
          ))}
        </select>
        <select
          value={direction}
          onChange={(e) => setDirection(e.target.value)}
          aria-label="Încasări / plăți"
        >
          <option value="">încasări și plăți</option>
          <option value="incoming">doar încasări</option>
          <option value="outgoing">doar plăți</option>
        </select>
        <input
          placeholder="Caută: număr, contrapartidă, destinație"
          value={q}
          onChange={(e) => setQ(e.target.value)}
        />
      </div>
      {error && (
        <div className="error" role="alert" style={{ whiteSpace: "pre-line" }}>
          {error}
        </div>
      )}
      {info && (
        <div className="hint" role="status">
          {info}
        </div>
      )}
      {!data && !error && <p className="muted">Se încarcă…</p>}
      {data && (
        <table className="grid">
          <thead>
            <tr>
              <th style={{ width: 24 }}>
                <input
                  type="checkbox"
                  aria-label="Bifează toate"
                  title="Bifează toate"
                  checked={allChecked}
                  onChange={() =>
                    setChecked(
                      allChecked
                        ? new Set()
                        : new Set(rows.map((r) => r.document_id)),
                    )
                  }
                />
              </th>
              <th style={{ width: 24 }} />
              <th>Data</th>
              <th>Nr.</th>
              <th className="num">Încasare</th>
              <th className="num">Plată</th>
              <th>Destinația plății</th>
              <th>Contrapartida</th>
              <th>Operațiunea</th>
              <th>Cont Dt</th>
              <th>Cont Kt</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr
                key={r.document_id}
                className={selected === r.document_id ? "sel" : ""}
                tabIndex={0}
                onClick={() => setSelected(r.document_id)}
                onDoubleClick={() => open(r)}
                onKeyDown={(e) => e.key === "Enter" && open(r)}
              >
                <td onClick={(e) => e.stopPropagation()}>
                  <input
                    type="checkbox"
                    aria-label="Bifează"
                    checked={checked.has(r.document_id)}
                    onChange={() => toggle(r.document_id)}
                  />
                </td>
                <td>
                  <StatusIcon posted={r.is_posted} />
                </td>
                <td>{day(r.doc_date)}</td>
                <td>{r.doc_number}</td>
                <td className="num">{r.receipt ? money(r.receipt) : ""}</td>
                <td className="num">{r.payment ? money(r.payment) : ""}</td>
                <td className="clip" title={r.purpose ?? ""}>
                  {r.purpose}
                </td>
                <td>{r.counterparty_name}</td>
                <td>
                  {r.operation_label}
                  {r.from_statement && (
                    <small className="muted"> · din extras</small>
                  )}
                </td>
                <td>
                  <b>{r.debit_account}</b>
                </td>
                <td>
                  <b>{r.credit_account}</b>
                </td>
              </tr>
            ))}
            {rows.length === 0 && (
              <tr>
                <td colSpan={11} className="muted">
                  Nu sunt încasări sau plăți pentru filtrele alese. Apăsați „+
                  Încasare”, „+ Plată” sau „Import extras”.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      )}
      {data && (
        <div className="bar">
          {data.opening !== null && (
            <span>
              Sold la început: <b>{money(data.opening)}</b>
            </span>
          )}
          <span>
            Încasat: <b>{money(data.receipts)}</b>
          </span>
          <span>
            Plătit: <b>{money(data.payments)}</b>
          </span>
          {data.closing !== null && (
            <span>
              Sold la sfârșit: <b>{money(data.closing)}</b>
            </span>
          )}
        </div>
      )}
      <p className="footer-note">
        Dublu clic deschide · <span className="kbd">Insert</span> document nou ·{" "}
        <span className="kbd">F9</span> copiază documentul selectat · bifa din
        antet le selectează pe toate. Soldurile și totalurile iau doar
        documentele înregistrate.
      </p>
    </div>
  );
}
