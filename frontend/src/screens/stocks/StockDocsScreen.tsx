import { useCallback, useEffect, useState } from "react";
import { notifyDocumentsChanged } from "../../lib/events";
import { api } from "../../api/client";
import type { PreviewRow } from "../../api/grants";
import { useCatalogs } from "../../catalog/useCatalogs";
import { Checkbox } from "../../components/Checkbox";
import { day, money, parseAmount, today } from "../../lib/format";
import { useAction } from "../../lib/useAction";
import { POSTING_ROLES, can, useShell } from "../../shell/tabs";
import { Messages, ReadOnlyNote } from "../admin/Messages";

interface Item {
  id: string;
  code: string;
  name: string;
  unit: string;
  account_id: string | null;
  account_code: string | null;
}
interface DocLine {
  id: string;
  stock_item_id: string;
  item_name: string | null;
  amount: string;
  deferred_amount: string;
}
interface Doc {
  id: string;
  document_id: string;
  kind: "intake" | "writeoff";
  doc_number: string | null;
  doc_date: string | null;
  grant_id: string | null;
  unused_in_month: boolean;
  total_amount: string | null;
  is_posted: boolean;
  lines: DocLine[];
}
interface Balance {
  stock_item_id: string;
  code: string;
  name: string;
  received: string;
  written_off: string;
  stock: string;
  deferred: string;
}
interface Control {
  expense_account: string;
  income_account: string;
  expense: string;
  income: string;
  difference: string;
  ok: boolean;
  rows: {
    grant_id: string | null;
    grant_code: string | null;
    grant_title: string;
    expense: string;
    income: string;
    difference: string;
    ok: boolean;
  }[];
}
interface FormLine {
  item: string;
  amount: string;
  deferred: string;
}

/** Acte de stoc pe material: intrare (cu „neutilizat în luna curentă” → 535) și casare / decontare (716 + 616). */
export function StockDocsScreen({ highlight }: { highlight?: string } = {}) {
  const { orgId, role } = useShell();
  const { catalogs } = useCatalogs(orgId);
  const base = `/organizations/${orgId}/stocks`;
  const editable = can(role, POSTING_ROLES);
  const year = new Date().getFullYear();
  const [items, setItems] = useState<Item[]>([]);
  const [docs, setDocs] = useState<Doc[]>([]);
  const [balances, setBalances] = useState<Balance[]>([]);
  const [control, setControl] = useState<Control | null>(null);
  const [preview, setPreview] = useState<PreviewRow[] | null>(null);
  const [kind, setKind] = useState<"intake" | "writeoff">("intake");
  const [date, setDate] = useState(today());
  const [grantId, setGrantId] = useState("");
  const [unused, setUnused] = useState(false);
  const [lines, setLines] = useState<FormLine[]>([
    { item: "", amount: "", deferred: "" },
  ]);
  const [newItem, setNewItem] = useState({ code: "", name: "", account: "" });
  const { busy, error, info, run, setError } = useAction();

  const load = useCallback(() => {
    Promise.all([
      api<Item[]>(`${base}/items`),
      api<Doc[]>(`${base}/docs`),
      api<Balance[]>(`${base}/balances`),
      api<Control>(
        `${base}/control-616-716?date_from=${year}-01-01&date_to=${year}-12-31`,
      ),
    ])
      .then(([i, d, b, c]) => {
        setItems(i);
        setDocs(d);
        setBalances(b);
        setControl(c);
        notifyDocumentsChanged("stocks");
      })
      .catch((e: Error) => setError(e.message));
  }, [base, year, setError]);
  useEffect(load, [load]);

  const stockAccounts = catalogs.accounts.filter((a) =>
    /^21[1367](\.|$)/.test(a.code),
  );
  const setLine = (i: number, patch: Partial<FormLine>) =>
    setLines(lines.map((l, k) => (k === i ? { ...l, ...patch } : l)));

  const body = () => {
    if (kind === "writeoff" && !grantId) throw new Error("Alegeți proiectul");
    return {
      kind,
      doc_date: date,
      grant_id: grantId || null,
      unused_in_month: kind === "intake" && unused,
      lines: lines.map((l, i) => {
        const amount = parseAmount(l.amount);
        if (!l.item || amount === null)
          throw new Error(`Rândul ${i + 1}: alegeți materialul și suma`);
        const deferred = l.deferred.trim() ? parseAmount(l.deferred) : null;
        return {
          stock_item_id: l.item,
          amount,
          deferred_amount: kind === "intake" && unused ? deferred : null,
        };
      }),
    };
  };
  const save = (andPost: boolean) =>
    run(async () => {
      const doc = await api<Doc>(`${base}/docs`, {
        method: "POST",
        body: body(),
      });
      if (andPost) await api(`${base}/docs/${doc.id}/post`, { method: "POST" });
      setPreview(null);
      setLines([{ item: "", amount: "", deferred: "" }]);
      load();
      return andPost
        ? `Actul ${doc.doc_number} a fost înregistrat.`
        : `Actul ${doc.doc_number} a fost salvat (ciornă).`;
    });
  const showPreview = (d: Doc) =>
    run(async () => {
      setPreview(
        await api<PreviewRow[]>(`${base}/docs/${d.id}/preview`, {
          method: "POST",
        }),
      );
    });
  const act = (d: Doc, what: "post" | "unpost" | "delete") =>
    run(async () => {
      if (what === "delete")
        await api(`${base}/docs/${d.id}`, { method: "DELETE" });
      else await api(`${base}/docs/${d.id}/${what}`, { method: "POST" });
      load();
      return what === "post"
        ? "Actul a fost înregistrat."
        : what === "unpost"
          ? "Înregistrarea a fost anulată."
          : "Actul a fost șters.";
    });
  const addItem = () =>
    run(async () => {
      await api(`${base}/items`, {
        method: "POST",
        body: {
          code: newItem.code.trim(),
          name: newItem.name.trim(),
          account_id: newItem.account || null,
        },
      });
      setNewItem({ code: "", name: "", account: "" });
      load();
      return "Materialul a fost adăugat.";
    });

  return (
    <>
      <h1>Acte de stoc (intrare / casare)</h1>
      <Messages error={error} info={info} />
      <ReadOnlyNote show={!editable} what="actele nu se pot modifica" />
      {control && (
        <p className={control.ok ? "" : "error"}>
          Cifra de control: cont {control.income_account} = cont{" "}
          {control.expense_account} — {money(control.income)} față de{" "}
          {money(control.expense)}
          {control.ok ? " ✔" : ` ✖ (diferență ${money(control.difference)})`}
          {control.rows
            .filter((r) => !r.ok)
            .map((r) => (
              <span key={r.grant_id ?? "-"} className="muted">
                {" "}
                · {r.grant_code ?? r.grant_title}: {money(r.income)} /{" "}
                {money(r.expense)}
              </span>
            ))}
          {!control.ok && (
            <span className="muted">
              {" "}
              — rulați „Închiderea lunii” pentru lunile cu diferență: ea
              recunoaște venitul din grant (Dt 537 Kt 616) pentru cheltuielile
              rămase.
            </span>
          )}
        </p>
      )}
      {editable && (
        <>
          <details className="add">
            <summary>+ Act nou</summary>
            <div className="form">
              <label htmlFor="s-kind">Tip</label>
              <select
                id="s-kind"
                value={kind}
                onChange={(e) =>
                  setKind(e.target.value as "intake" | "writeoff")
                }
              >
                <option value="intake">Intrare în stoc</option>
                <option value="writeoff">Casare / decontare (consum)</option>
              </select>
              <label htmlFor="s-date">Data</label>
              <input
                id="s-date"
                type="date"
                value={date}
                onChange={(e) => e.target.value && setDate(e.target.value)}
              />
              <label htmlFor="s-grant">
                Proiect {kind === "intake" ? "(finanțator)" : ""}
              </label>
              <select
                id="s-grant"
                value={grantId}
                onChange={(e) => setGrantId(e.target.value)}
              >
                <option value="" />
                {catalogs.grants.map((g) => (
                  <option key={g.id} value={g.id}>
                    {g.code} {g.title}
                  </option>
                ))}
              </select>
              {kind === "intake" && (
                <Checkbox
                  checked={unused}
                  onChange={(e) => setUnused(e.target.checked)}
                  label="Neutilizat în luna curentă (se trece pe venituri anticipate: Dt 537 — Kt 535)"
                />
              )}
            </div>
            <table className="grid">
              <thead>
                <tr>
                  <th>Material</th>
                  <th className="num">Suma</th>
                  {kind === "intake" && unused && (
                    <th className="num">Neutilizat (implicit tot)</th>
                  )}
                  <th />
                </tr>
              </thead>
              <tbody>
                {lines.map((l, i) => (
                  <tr key={i}>
                    <td>
                      <select
                        aria-label="Material"
                        value={l.item}
                        onChange={(e) => setLine(i, { item: e.target.value })}
                      >
                        <option value="" />
                        {items.map((it) => (
                          <option key={it.id} value={it.id}>
                            {it.code} — {it.name}
                            {it.account_code ? ` (${it.account_code})` : ""}
                          </option>
                        ))}
                      </select>
                    </td>
                    <td className="num">
                      <input
                        aria-label="Suma"
                        size={10}
                        value={l.amount}
                        onChange={(e) => setLine(i, { amount: e.target.value })}
                      />
                    </td>
                    {kind === "intake" && unused && (
                      <td className="num">
                        <input
                          aria-label="Neutilizat"
                          size={10}
                          value={l.deferred}
                          onChange={(e) =>
                            setLine(i, { deferred: e.target.value })
                          }
                        />
                      </td>
                    )}
                    <td>
                      {lines.length > 1 && (
                        <button
                          className="link"
                          onClick={() =>
                            setLines(lines.filter((_, k) => k !== i))
                          }
                        >
                          Șterge
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            <div className="bar">
              <button
                className="b"
                onClick={() =>
                  setLines([...lines, { item: "", amount: "", deferred: "" }])
                }
              >
                + Rând
              </button>
              <button className="b" disabled={busy} onClick={() => save(false)}>
                Salvează ciornă
              </button>
              <button
                className="b primary"
                disabled={busy}
                onClick={() => save(true)}
              >
                Salvează și înregistrează
              </button>
            </div>
          </details>
          <details className="add">
            <summary>+ Material nou</summary>
            <div className="form">
              <label htmlFor="n-code">Cod</label>
              <input
                id="n-code"
                value={newItem.code}
                onChange={(e) =>
                  setNewItem({ ...newItem, code: e.target.value })
                }
              />
              <label htmlFor="n-name">Denumire</label>
              <input
                id="n-name"
                value={newItem.name}
                onChange={(e) =>
                  setNewItem({ ...newItem, name: e.target.value })
                }
              />
              <label htmlFor="n-acc">Cont implicit</label>
              <select
                id="n-acc"
                value={newItem.account}
                onChange={(e) =>
                  setNewItem({ ...newItem, account: e.target.value })
                }
              >
                <option value="" />
                {stockAccounts.map((a) => (
                  <option key={a.id} value={a.id}>
                    {a.code} {a.name}
                  </option>
                ))}
              </select>
              <div className="bar">
                <button
                  className="b"
                  disabled={
                    busy || !newItem.code.trim() || !newItem.name.trim()
                  }
                  onClick={addItem}
                >
                  Adaugă materialul
                </button>
              </div>
            </div>
          </details>
        </>
      )}
      <section>
        <h2>Acte</h2>
        {preview && (
          <table className="grid">
            <thead>
              <tr>
                <th>Dt</th>
                <th>Kt</th>
                <th className="num">Suma</th>
                <th>Regula</th>
              </tr>
            </thead>
            <tbody>
              {preview.map((p, i) => (
                <tr key={i}>
                  <td>{p.debit_account}</td>
                  <td>{p.credit_account}</td>
                  <td className="num">{money(p.amount)}</td>
                  <td className="muted">{p.source_ref}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        <table className="grid">
          <thead>
            <tr>
              <th>Nr.</th>
              <th>Data</th>
              <th>Tip</th>
              <th>Proiect</th>
              <th>Materiale</th>
              <th className="num">Suma</th>
              <th>Stare</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {docs.map((d) => (
              <tr
                key={d.id}
                className={d.document_id === highlight ? "sel" : undefined}
                ref={
                  d.document_id === highlight
                    ? (el) => el?.scrollIntoView({ block: "center" })
                    : undefined
                }
              >
                <td>{d.doc_number}</td>
                <td>{day(d.doc_date)}</td>
                <td>
                  {d.kind === "intake"
                    ? `Intrare${d.unused_in_month ? " (neutilizat)" : ""}`
                    : "Casare"}
                </td>
                <td>
                  {catalogs.grants.find((g) => g.id === d.grant_id)?.code ?? ""}
                </td>
                <td>{d.lines.map((l) => l.item_name).join(", ")}</td>
                <td className="num">{money(d.total_amount)}</td>
                <td>{d.is_posted ? "înregistrat" : "ciornă"}</td>
                <td>
                  {editable &&
                    (d.is_posted ? (
                      <button
                        className="link"
                        disabled={busy}
                        onClick={() => act(d, "unpost")}
                      >
                        Anulează înregistrarea
                      </button>
                    ) : (
                      <>
                        <button
                          className="link"
                          disabled={busy}
                          onClick={() => showPreview(d)}
                        >
                          Dt/Kt
                        </button>{" "}
                        <button
                          className="link"
                          disabled={busy}
                          onClick={() => act(d, "post")}
                        >
                          Înregistrează
                        </button>{" "}
                        <button
                          className="link"
                          disabled={busy}
                          onClick={() => act(d, "delete")}
                        >
                          Șterge
                        </button>
                      </>
                    ))}
                </td>
              </tr>
            ))}
            {docs.length === 0 && (
              <tr>
                <td colSpan={8} className="muted">
                  Nu sunt acte.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </section>
      <section>
        <h2>Solduri pe material</h2>
        <table className="grid">
          <thead>
            <tr>
              <th>Material</th>
              <th className="num">Intrat</th>
              <th className="num">Casat</th>
              <th className="num">Stoc</th>
              <th className="num">Pe venituri anticipate (535)</th>
            </tr>
          </thead>
          <tbody>
            {balances.map((b) => (
              <tr key={b.stock_item_id}>
                <td>
                  {b.code} — {b.name}
                </td>
                <td className="num">{money(b.received)}</td>
                <td className="num">{money(b.written_off)}</td>
                <td className="num">{money(b.stock)}</td>
                <td className="num">{money(b.deferred)}</td>
              </tr>
            ))}
            {balances.length === 0 && (
              <tr>
                <td colSpan={5} className="muted">
                  Nu sunt mișcări.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </section>
    </>
  );
}
