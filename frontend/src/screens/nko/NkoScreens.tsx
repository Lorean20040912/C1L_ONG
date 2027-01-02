import { useCallback, useEffect, useState } from "react";
import { api } from "../../api/client";
import { grantLabel, useCatalogs } from "../../catalog/useCatalogs";
import { day, money, today } from "../../lib/format";
import { useAction } from "../../lib/useAction";
import { Messages, ReadOnlyNote } from "../admin/Messages";
import { POSTING_ROLES, can, useShell } from "../../shell/tabs";

const COLUMNS: [string, string][] = [
  ["receipts", "Încasări"],
  ["expenses", "Cheltuieli"],
  ["balance", "Sold"],
  ["currency_receipts", "Încasări (valuta proiectului)"],
  ["currency_expenses", "Cheltuieli (valuta proiectului)"],
  ["planned", "Planificat"],
  ["remaining", "Rest de cheltuit"],
];
const METHODS: [string, string][] = [
  ["equal_receipts_month", "Egal între proiectele cu încasări în lună"],
  ["equal_receipts_cumulative", "Egal între proiectele cu încasări (total cumulat)"],
  ["direct_expenses", "Proporțional cu cheltuielile directe (fără articol)"],
  ["direct_expenses_item", "Proporțional cu cheltuielile directe pe articol"],
];

interface StatementRow {
  grant_code: string;
  grant_title: string;
  budget_line: string | null;
  [key: string]: string | null;
}
interface Variant {
  id: string;
  name: string;
  group_by: string;
  method: string | null;
  columns: string[];
}

/** „Fișa pe proiecte”: încasări și cheltuieli pe proiect sau pe linii bugetare, cu variante proprii. */
export function ProjectStatementScreen() {
  const { orgId, role } = useShell();
  const base = `/organizations/${orgId}/nko`;
  const [start, setStart] = useState(`${new Date().getFullYear()}-01-01`);
  const [end, setEnd] = useState(today());
  const [groupBy, setGroupBy] = useState("project");
  const [method, setMethod] = useState("");
  const [columns, setColumns] = useState<string[]>(COLUMNS.map(([k]) => k));
  const [rows, setRows] = useState<StatementRow[]>([]);
  const [variants, setVariants] = useState<Variant[]>([]);
  const [name, setName] = useState("");
  const { error, info, run, setError } = useAction();
  const editable = can(role, POSTING_ROLES);

  const loadVariants = useCallback(() => {
    api<Variant[]>(`${base}/report-variants`).then(setVariants).catch((e: Error) => setError(e.message));
  }, [base, setError]);
  useEffect(loadVariants, [loadVariants]);

  const show = () =>
    run(async () => {
      const q = new URLSearchParams({ start, end, group_by: groupBy, columns: columns.join(",") });
      if (method) q.set("method", method);
      const out = await api<{ rows: StatementRow[] }>(`${base}/reports/project-statement?${q}`);
      setRows(out.rows);
    });
  const saveVariant = () =>
    run(async () => {
      if (!name.trim()) throw new Error("Dați un nume variantei");
      await api(`${base}/report-variants`, {
        method: "PUT",
        body: { report: "project-statement", name: name.trim(), group_by: groupBy, method: method || null, columns },
      });
      loadVariants();
      return "Varianta a fost salvată.";
    });
  const apply = (v: Variant) => {
    setGroupBy(v.group_by);
    setMethod(v.method ?? "");
    setColumns(v.columns.length ? v.columns : COLUMNS.map(([k]) => k));
  };
  const toggle = (key: string) => setColumns((c) => (c.includes(key) ? c.filter((x) => x !== key) : [...c, key]));

  return (
    <>
      <h1>Fișa pe proiecte</h1>
      <Messages error={error} info={info} />
      <div className="toolbar">
        <label>De la <input type="date" value={start} onChange={(e) => setStart(e.target.value)} /></label>
        <label>Până la <input type="date" value={end} onChange={(e) => setEnd(e.target.value)} /></label>
        <label>Grupare
          <select value={groupBy} onChange={(e) => setGroupBy(e.target.value)}>
            <option value="project">Pe proiecte (încasări și cheltuieli)</option>
            <option value="budget_line">Pe linii bugetare (cheltuieli)</option>
          </select>
        </label>
        <label>Metoda de consum
          <select value={method} onChange={(e) => setMethod(e.target.value)}>
            <option value="">Din politica contabilă ONG</option>
            <option value="accrual">Angajamente</option>
            <option value="cash">De casă</option>
          </select>
        </label>
        <button onClick={show}>Generează</button>
      </div>
      <div className="toolbar">
        {COLUMNS.map(([key, label]) => (
          <label key={key}><input type="checkbox" checked={columns.includes(key)} onChange={() => toggle(key)} /> {label}</label>
        ))}
      </div>
      <div className="toolbar">
        <label>Variante salvate
          <select value="" onChange={(e) => { const v = variants.find((x) => x.id === e.target.value); if (v) apply(v); }}>
            <option value="">Alegeți…</option>
            {variants.map((v) => <option key={v.id} value={v.id}>{v.name}</option>)}
          </select>
        </label>
        {editable && (
          <>
            <input placeholder="Numele variantei" value={name} onChange={(e) => setName(e.target.value)} />
            <button onClick={saveVariant}>Salvează varianta</button>
          </>
        )}
      </div>
      <table className="grid">
        <thead>
          <tr>
            <th>Proiect</th>
            {groupBy === "budget_line" && <th>Linia bugetară</th>}
            {COLUMNS.filter(([k]) => columns.includes(k)).map(([k, l]) => <th key={k} className="num">{l}</th>)}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={i}>
              <td>{r.grant_code} {r.grant_title}</td>
              {groupBy === "budget_line" && <td>{r.budget_line}</td>}
              {COLUMNS.filter(([k]) => columns.includes(k)).map(([k]) => <td key={k} className="num">{money(r[k])}</td>)}
            </tr>
          ))}
          {rows.length === 0 && <tr><td colSpan={9}>Alegeți perioada și apăsați „Generează”.</td></tr>}
        </tbody>
      </table>
    </>
  );
}

interface DistRow { grant_code: string; budget_line_code: string; base: string; coefficient: string; amount: string }
interface DistPlan { pool: string; amount: string; rows: DistRow[]; errors: string[] }
interface DistDoc { id: string; year: number; month: number; cost_item_id: string; method: string; amount: string }

/** „Distribuirea cheltuielilor pe proiecte”: costurile de pe 824.2 pe articole → Dt 716 pe linii / Kt 824.2 și Dt 537 / Kt 616. */
export function CostDistributionScreen() {
  const { orgId, role } = useShell();
  const { catalogs } = useCatalogs(orgId);
  const base = `/organizations/${orgId}/nko/cost-distributions`;
  const now = new Date();
  const [year, setYear] = useState(now.getFullYear());
  const [month, setMonth] = useState(now.getMonth() + 1);
  const [itemId, setItemId] = useState("");
  const [method, setMethod] = useState(METHODS[3][0]);
  const [plan, setPlan] = useState<DistPlan | null>(null);
  const [docs, setDocs] = useState<DistDoc[]>([]);
  const { error, info, run, setError } = useAction();
  const editable = can(role, POSTING_ROLES);

  const load = useCallback(() => {
    api<DistDoc[]>(base).then(setDocs).catch((e: Error) => setError(e.message));
  }, [base, setError]);
  useEffect(load, [load]);

  const body = () => {
    if (!itemId) throw new Error("Alegeți articolul de cheltuieli");
    return { year, month, cost_item_id: itemId, method };
  };
  const preview = () => run(async () => setPlan(await api<DistPlan>(`${base}/preview`, { method: "POST", body: body() })));
  const save = () =>
    run(async () => {
      await api(base, { method: "POST", body: body() });
      setPlan(null);
      load();
      return "Distribuirea a fost înregistrată.";
    });
  const cancel = (d: DistDoc) =>
    run(async () => {
      await api(`${base}/${d.id}`, { method: "DELETE" });
      load();
      return "Distribuirea a fost anulată.";
    });

  return (
    <>
      <h1>Distribuirea cheltuielilor pe proiecte</h1>
      <ReadOnlyNote show={!editable} what="distribuirea o înregistrează contabilul" />
      <Messages error={error} info={info} />
      <div className="toolbar">
        <label>An <input type="number" value={year} onChange={(e) => setYear(Number(e.target.value))} /></label>
        <label>Luna <input type="number" min={1} max={12} value={month} onChange={(e) => setMonth(Number(e.target.value))} /></label>
        <label>Articol de cheltuieli
          <select value={itemId} onChange={(e) => setItemId(e.target.value)}>
            <option value="">Alegeți…</option>
            {catalogs.costItems.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
          </select>
        </label>
        <label>Metoda
          <select value={method} onChange={(e) => setMethod(e.target.value)}>
            {METHODS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}
          </select>
        </label>
        <button onClick={preview}>Previzualizare</button>
        {editable && plan && plan.errors.length === 0 && <button onClick={save}>Înregistrează</button>}
      </div>
      {plan && (
        <>
          <p>Acumulat pe 824.2: {money(plan.pool)} · de distribuit: {money(plan.amount)}</p>
          {plan.errors.map((e) => <p key={e} className="error">{e}</p>)}
          <table className="grid">
            <thead><tr><th>Proiect</th><th>Linia</th><th className="num">Baza</th><th className="num">Coeficient</th><th className="num">Suma</th></tr></thead>
            <tbody>
              {plan.rows.map((r, i) => (
                <tr key={i}><td>{r.grant_code}</td><td>{r.budget_line_code}</td><td className="num">{money(r.base)}</td><td className="num">{r.coefficient}</td><td className="num">{money(r.amount)}</td></tr>
              ))}
            </tbody>
          </table>
        </>
      )}
      <h2>Documente înregistrate</h2>
      <table className="grid">
        <thead><tr><th>Luna</th><th>Articol</th><th>Metoda</th><th className="num">Suma</th><th /></tr></thead>
        <tbody>
          {docs.map((d) => (
            <tr key={d.id}>
              <td>{String(d.month).padStart(2, "0")}.{d.year}</td>
              <td>{catalogs.costItems.find((c) => c.id === d.cost_item_id)?.name}</td>
              <td>{METHODS.find(([k]) => k === d.method)?.[1]}</td>
              <td className="num">{money(d.amount)}</td>
              <td>{editable && <button onClick={() => cancel(d)}>Anulează</button>}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </>
  );
}

interface CloseRow { grant_code: string; budget_line_code: string; amount: string; currency: string | null; currency_amount: string | null; rate: string | null }
interface ClosePlan { total: string; rows: CloseRow[]; notes: string[] }

/** Regulamentul lunar „Închiderea contului 537”: Dt 425 (contul proiectului) — Kt 537, la cursul liniei bugetare. */
export function Closing537Screen() {
  const { orgId, role } = useShell();
  const now = new Date();
  const [year, setYear] = useState(now.getFullYear());
  const [month, setMonth] = useState(now.getMonth() + 1);
  const [plan, setPlan] = useState<ClosePlan | null>(null);
  const { error, info, run } = useAction();
  const editable = can(role, POSTING_ROLES);
  const url = `/organizations/${orgId}/nko/closing-537/${year}/${month}`;
  const preview = () => run(async () => setPlan(await api<ClosePlan>(url)));
  const execute = () =>
    run(async () => {
      await api(url, { method: "POST" });
      setPlan(await api<ClosePlan>(url));
      return "Închiderea contului 537 a fost înregistrată.";
    });

  return (
    <>
      <h1>Închiderea contului 537</h1>
      <ReadOnlyNote show={!editable} what="închiderea o înregistrează contabilul" />
      <Messages error={error} info={info} />
      <div className="toolbar">
        <label>An <input type="number" value={year} onChange={(e) => setYear(Number(e.target.value))} /></label>
        <label>Luna <input type="number" min={1} max={12} value={month} onChange={(e) => setMonth(Number(e.target.value))} /></label>
        <button onClick={preview}>Previzualizare</button>
        {editable && plan && plan.rows.length > 0 && <button onClick={execute}>Execută închiderea</button>}
      </div>
      {plan && (
        <>
          <table className="grid">
            <thead><tr><th>Proiect</th><th>Linia</th><th className="num">Suma (MDL)</th><th>Valuta</th><th className="num">Suma în valută</th><th className="num">Cursul liniei</th></tr></thead>
            <tbody>
              {plan.rows.map((r, i) => (
                <tr key={i}><td>{r.grant_code}</td><td>{r.budget_line_code}</td><td className="num">{money(r.amount)}</td><td>{r.currency}</td><td className="num">{r.currency_amount ? money(r.currency_amount) : ""}</td><td className="num">{r.rate}</td></tr>
              ))}
              {plan.rows.length === 0 && <tr><td colSpan={6}>Nu există sold Dt 537 de închis.</td></tr>}
            </tbody>
          </table>
          <p>Total: {money(plan.total)}</p>
          {plan.notes.map((n) => <p key={n}>{n}</p>)}
        </>
      )}
    </>
  );
}

interface AccrualRow { donor_id: string | null; donor_name?: string | null; currency: string; currency_amount: string; rate: string; amount: string }
interface Accrual { id: string; grant_id: string; doc_date: string; total: string; debt_balance: string; rows: AccrualRow[] }

/** „Calcul surse țintă” (datoria de finanțare): Dt 234.4 (MDL) / 234.4.1 (valută) — Kt contul proiectului. */
export function FundingAccrualScreen() {
  const { orgId, role } = useShell();
  const { catalogs } = useCatalogs(orgId);
  const base = `/organizations/${orgId}/nko/funding-accruals`;
  const [grantId, setGrantId] = useState("");
  const [date, setDate] = useState(today());
  const [rows, setRows] = useState<AccrualRow[]>([]);
  const [docs, setDocs] = useState<Accrual[]>([]);
  const { error, info, run, setError } = useAction();
  const editable = can(role, POSTING_ROLES);
  const eligible = catalogs.grants.filter((g) => (g as { accrue_funding_debt?: boolean }).accrue_funding_debt);

  const load = useCallback(() => {
    api<Accrual[]>(base).then(setDocs).catch((e: Error) => setError(e.message));
  }, [base, setError]);
  useEffect(load, [load]);

  const fill = () =>
    run(async () => {
      if (!grantId) throw new Error("Alegeți proiectul");
      setRows(await api<AccrualRow[]>(`${base}/fill?grant_id=${grantId}&on_date=${date}`));
    });
  const save = () =>
    run(async () => {
      await api(base, { method: "POST", body: { grant_id: grantId, doc_date: date, rows: rows.map((r) => ({ donor_id: r.donor_id, currency_amount: r.currency_amount, amount: r.amount })) } });
      setRows([]);
      load();
      return "Datoria de finanțare a fost înregistrată.";
    });
  const cancel = (d: Accrual) =>
    run(async () => {
      await api(`${base}/${d.id}`, { method: "DELETE" });
      load();
      return "Documentul a fost anulat.";
    });
  const setAmount = (i: number, v: string) => setRows((rs) => rs.map((r, j) => (j === i ? { ...r, amount: v } : r)));

  return (
    <>
      <h1>Calcul surse țintă</h1>
      <ReadOnlyNote show={!editable} what="documentul îl înregistrează contabilul" />
      <Messages error={error} info={info} />
      <p>Doar proiectele cu „Calculează datorie de finanțare”. Datoria se stinge prin încasarea țintă (Dt bancă / casă — Kt 234.4).</p>
      <div className="toolbar">
        <label>Proiect
          <select value={grantId} onChange={(e) => setGrantId(e.target.value)}>
            <option value="">Alegeți…</option>
            {eligible.map((g) => <option key={g.id} value={g.id}>{g.code} {g.title}</option>)}
          </select>
        </label>
        <label>Data <input type="date" value={date} onChange={(e) => setDate(e.target.value)} /></label>
        <button onClick={fill}>Completează</button>
        {editable && rows.length > 0 && <button onClick={save}>Înregistrează</button>}
      </div>
      {rows.length > 0 && (
        <table className="grid">
          <thead><tr><th>Donor</th><th>Valuta</th><th className="num">Suma în valută</th><th className="num">Curs</th><th className="num">Suma în lei</th></tr></thead>
          <tbody>
            {rows.map((r, i) => (
              <tr key={i}>
                <td>{r.donor_name ?? "—"}</td><td>{r.currency}</td><td className="num">{money(r.currency_amount)}</td><td className="num">{r.rate}</td>
                <td className="num"><input value={r.amount} onChange={(e) => setAmount(i, e.target.value)} /></td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <h2>Documente înregistrate</h2>
      <table className="grid">
        <thead><tr><th>Data</th><th>Proiect</th><th className="num">Suma</th><th className="num">Datorie rămasă</th><th /></tr></thead>
        <tbody>
          {docs.map((d) => (
            <tr key={d.id}>
              <td>{day(d.doc_date)}</td><td>{grantLabel(catalogs.grants, d.grant_id)}</td>
              <td className="num">{money(d.total)}</td><td className="num">{money(d.debt_balance)}</td>
              <td>{editable && <button onClick={() => cancel(d)}>Anulează</button>}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </>
  );
}
