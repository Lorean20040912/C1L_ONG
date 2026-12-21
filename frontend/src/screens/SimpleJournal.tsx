import { useCallback, useEffect, useState } from "react";
import { api } from "../api/client";
import { day, money, today } from "../lib/format";
import { useAction } from "../lib/useAction";
import { Messages } from "./admin/Messages";
import { POSTING_ROLES, can, useShell } from "../shell/tabs";
import { Checkbox } from "../components/Checkbox";

interface Entry {
  id: number;
  document_id: string;
  entry_date: string;
  kind: "income" | "expense";
  category: string;
  amount: string;
  is_deductible: boolean;
  description: string | null;
  auto?: boolean;
}
interface Journal {
  entries: Entry[];
  income: string;
  expense: string;
  deductible_expense: string;
  result: string;
}

/** Registrul-jurnal de venituri și cheltuieli (partida simplă, ÎI / GȚ). */
export function SimpleJournal() {
  const { orgId, role } = useShell();
  const [data, setData] = useState<Journal | null>(null);
  const [from, setFrom] = useState(`${new Date().getFullYear()}-01-01`);
  const [to, setTo] = useState(today());
  const [docs, setDocs] = useState<
    {
      id: string;
      doc_number: string | null;
      doc_date: string | null;
      total_amount: string | null;
    }[]
  >([]);
  useEffect(() => {
    api<typeof docs>(`/organizations/${orgId}/documents`)
      .then(setDocs)
      .catch(() => setDocs([]));
  }, [orgId]);
  const [form, setForm] = useState({
    document_id: "",
    entry_date: today(),
    kind: "income",
    category: "",
    amount: "",
    is_deductible: true,
  });
  const { busy, error, run } = useAction();
  const base = `/organizations/${orgId}/simple-ledger`;
  const editable = can(role, POSTING_ROLES);

  const load = useCallback(
    () =>
      api<Journal>(`${base}?date_from=${from}&date_to=${to}`)
        .then(setData)
        .catch(() => setData(null)),
    [base, from, to],
  );
  useEffect(() => {
    load();
  }, [load]);

  const add = () =>
    run(async () => {
      await api(`${base}/entries`, { method: "POST", body: form });
      setForm({ ...form, category: "", amount: "" });
      await load();
    });
  const setAuto = (e: Entry, is_deductible: boolean, category: string) =>
    run(async () => {
      await api(`${base}/auto/${e.id}`, {
        method: "PUT",
        body: { category, is_deductible },
      });
      await load();
    });
  const remove = (id: number) =>
    run(async () => {
      await api(`${base}/entries/${id}`, { method: "DELETE" });
      await load();
    });

  return (
    <>
      <h1>Registru-jurnal de venituri și cheltuieli</h1>
      <p className="muted">
        Venitul se înregistrează la încasare, cheltuiala la plată: rândurile vin
        singure din documentele de casă și bancă (încasări de la clienți, plăți
        către furnizori, salarii, impozite). Mai jos se adaugă doar operațiunile
        fără document în program.
      </p>
      <Messages error={error} info={null} />
      <div className="bar">
        <input
          type="date"
          value={from}
          onChange={(e) => setFrom(e.target.value)}
          aria-label="De la"
        />
        <input
          type="date"
          value={to}
          onChange={(e) => setTo(e.target.value)}
          aria-label="Până la"
        />
      </div>
      {editable && (
        <details className="add">
          <summary>+ Operațiune fără încasare / plată în program</summary>
          <div className="form">
            <label htmlFor="sj-doc">Documentul</label>
            <select
              id="sj-doc"
              value={form.document_id}
              onChange={(e) =>
                setForm({ ...form, document_id: e.target.value })
              }
            >
              <option value="">— alegeți —</option>
              {docs.map((d) => (
                <option key={d.id} value={d.id}>
                  {d.doc_number ?? "fără nr."} din{" "}
                  {d.doc_date ? day(d.doc_date) : "—"}
                  {d.total_amount ? ` · ${money(d.total_amount)}` : ""}
                </option>
              ))}
            </select>
            <label htmlFor="sj-date">Data</label>
            <input
              id="sj-date"
              type="date"
              value={form.entry_date}
              onChange={(e) => setForm({ ...form, entry_date: e.target.value })}
            />
            <label htmlFor="sj-kind">Tipul</label>
            <select
              id="sj-kind"
              value={form.kind}
              onChange={(e) => setForm({ ...form, kind: e.target.value })}
            >
              <option value="income">Venit (încasare)</option>
              <option value="expense">Cheltuială (plată)</option>
            </select>
            <label htmlFor="sj-cat">Categoria</label>
            <input
              id="sj-cat"
              list="sj-cats"
              placeholder="ex. Vânzări, Chirie, Materiale"
              value={form.category}
              onChange={(e) => setForm({ ...form, category: e.target.value })}
            />
            <datalist id="sj-cats">
              {[...new Set(data?.entries.map((x) => x.category) ?? [])].map(
                (c) => (
                  <option key={c} value={c} />
                ),
              )}
            </datalist>
            <label htmlFor="sj-amt">Suma</label>
            <input
              id="sj-amt"
              value={form.amount}
              inputMode="decimal"
              onChange={(e) => setForm({ ...form, amount: e.target.value })}
            />
            <Checkbox
              label="Deductibilă"
              checked={form.is_deductible}
              onChange={(e) =>
                setForm({ ...form, is_deductible: e.target.checked })
              }
            />
            <button
              className="b primary"
              disabled={
                busy || !form.document_id || !form.category || !form.amount
              }
              onClick={add}
            >
              Adaugă
            </button>
          </div>
        </details>
      )}
      <table className="grid">
        <thead>
          <tr>
            <th>Data</th>
            <th>Categoria</th>
            <th className="num">Venit</th>
            <th className="num">Cheltuială</th>
            <th>Deductibilă</th>
            {editable && <th />}
          </tr>
        </thead>
        <tbody>
          {data?.entries.map((e) => (
            <tr key={e.id}>
              <td>{day(e.entry_date)}</td>
              <td>
                {e.category}
                {e.description ? (
                  <div className="muted">{e.description}</div>
                ) : null}
              </td>
              <td className="num">
                {e.kind === "income" ? money(e.amount) : ""}
              </td>
              <td className="num">
                {e.kind === "expense" ? money(e.amount) : ""}
              </td>
              <td>
                {e.kind !== "expense" ? (
                  ""
                ) : e.auto && editable ? (
                  <Checkbox
                    label={e.is_deductible ? "da" : "nu"}
                    checked={e.is_deductible}
                    disabled={busy}
                    title="Debifați pentru plățile nedeductibile (de ex. impozitul pe venit al titularului, cheltuielile personale)"
                    onChange={(ev) => setAuto(e, ev.target.checked, e.category)}
                  />
                ) : e.is_deductible ? (
                  "da"
                ) : (
                  "nu"
                )}
              </td>
              {editable && (
                <td>
                  {e.auto ? (
                    <button
                      className="b"
                      disabled={busy}
                      title="Rândul vine din documentul de încasare / plată; aici se schimbă doar categoria și deductibilitatea"
                      onClick={() => {
                        const c = window.prompt(
                          "Categoria rândului",
                          e.category,
                        );
                        if (c !== null) setAuto(e, e.is_deductible, c);
                      }}
                    >
                      Categoria
                    </button>
                  ) : (
                    <button
                      className="b"
                      disabled={busy}
                      onClick={() => remove(e.id)}
                    >
                      Șterge
                    </button>
                  )}
                </td>
              )}
            </tr>
          ))}
        </tbody>
        {data && (
          <tfoot>
            <tr>
              <th colSpan={2}>Total</th>
              <th className="num">{money(data.income)}</th>
              <th className="num">{money(data.expense)}</th>
              <th colSpan={editable ? 2 : 1}>
                Deductibile: {money(data.deductible_expense)} · Rezultat:{" "}
                {money(data.result)}
              </th>
            </tr>
          </tfoot>
        )}
      </table>
    </>
  );
}
