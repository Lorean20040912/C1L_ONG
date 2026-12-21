import { useCallback, useEffect, useState } from "react";
import { api, openFile } from "../../api/client";
import { useCatalogs } from "../../catalog/useCatalogs";
import { day, money, today } from "../../lib/format";
import { useAction } from "../../lib/useAction";
import { POSTING_ROLES, can, useShell } from "../../shell/tabs";
import { Messages } from "../admin/Messages";

/** Ecranele lotului L1 „Mijloace financiare”: valute, articole de mișcare, registru de casă, registrul documentelor
 *  bănești, extras de cont, avansuri nejustificate, documente bănești și registratoare fiscale. */

function useBase() {
  const { orgId, role } = useShell();
  return {
    orgId,
    base: `/organizations/${orgId}/cashfin`,
    allowed: can(role, POSTING_ROLES),
  };
}

function monthStart(): string {
  return today().slice(0, 8) + "01";
}

function Period({
  from,
  to,
  setFrom,
  setTo,
}: {
  from: string;
  to: string;
  setFrom: (v: string) => void;
  setTo: (v: string) => void;
}) {
  return (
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
        <input type="date" value={to} onChange={(e) => setTo(e.target.value)} />
      </label>
    </div>
  );
}

// ───────────────────────── valute ─────────────────────────

interface Currency {
  id: string;
  code: string;
  name: string;
  symbol: string | null;
  nominal: number;
  is_main: boolean;
  is_active: boolean;
  last_rate: string | null;
  last_rate_date: string | null;
  numeric_code: string | null;
}

export function CurrenciesScreen() {
  const { base, allowed } = useBase();
  const [rows, setRows] = useState<Currency[]>([]);
  const [code, setCode] = useState("");
  const [name, setName] = useState("");
  const [bulk, setBulk] = useState("");
  const { busy, error, info, run } = useAction();
  const load = useCallback(
    () =>
      api<Currency[]>(`${base}/currencies`)
        .then(setRows)
        .catch(() => {}),
    [base],
  );
  useEffect(() => {
    load();
  }, [load]);

  const add = () =>
    run(async () => {
      await api(`${base}/currencies`, {
        method: "POST",
        body: { code: code.trim(), name: name.trim() },
      });
      setCode("");
      setName("");
      await load();
      return "Valuta a fost adăugată.";
    });
  const toggle = (c: Currency) =>
    run(async () => {
      await api(`${base}/currencies/${c.id}`, {
        method: "PUT",
        body: {
          code: c.code,
          name: c.name,
          symbol: c.symbol,
          numeric_code: c.numeric_code,
          nominal: c.nominal,
          is_active: !c.is_active,
        },
      });
      await load();
    });
  const importRates = () =>
    run(async () => {
      const r = await api<{ saved: number }>(`${base}/exchange-rates/bulk`, {
        method: "POST",
        body: { text: bulk },
      });
      setBulk("");
      await load();
      return `Au fost salvate ${r.saved} cursuri.`;
    });

  return (
    <>
      <h1>Valute</h1>
      <Messages error={error} info={info} />
      <table className="grid">
        <thead>
          <tr>
            <th>Cod</th>
            <th>Denumire</th>
            <th>Nominal</th>
            <th>Ultimul curs BNM</th>
            <th>Data</th>
            <th>Activă</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((c) => (
            <tr key={c.id}>
              <td>
                {c.code}
                {c.is_main ? " (principală)" : ""}
              </td>
              <td>{c.name}</td>
              <td className="num">{c.nominal}</td>
              <td className="num">{c.last_rate ?? "—"}</td>
              <td>{day(c.last_rate_date)}</td>
              <td>
                {allowed && !c.is_main ? (
                  <input
                    type="checkbox"
                    checked={c.is_active}
                    disabled={busy}
                    onChange={() => toggle(c)}
                    aria-label={`Activă ${c.code}`}
                  />
                ) : c.is_active ? (
                  "da"
                ) : (
                  "nu"
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {allowed && (
        <div className="form">
          <label htmlFor="cu-code">Valută nouă: cod</label>
          <input
            id="cu-code"
            value={code}
            maxLength={3}
            onChange={(e) => setCode(e.target.value)}
          />
          <label htmlFor="cu-name">Denumire</label>
          <input
            id="cu-name"
            value={name}
            onChange={(e) => setName(e.target.value)}
          />
          <div className="bar">
            <button
              className="b"
              disabled={busy || code.trim().length !== 3 || !name.trim()}
              onClick={add}
            >
              Adaugă valuta
            </button>
          </div>
          <label htmlFor="cu-bulk">
            Import manual de cursuri (rânduri „2026-11-30;EUR;19.7543”)
          </label>
          <textarea
            id="cu-bulk"
            rows={5}
            value={bulk}
            onChange={(e) => setBulk(e.target.value)}
          />
          <div className="bar">
            <button
              className="b primary"
              disabled={busy || !bulk.trim()}
              onClick={importRates}
            >
              Importă cursurile
            </button>
          </div>
        </div>
      )}
    </>
  );
}

// ───────────────────────── articole de mișcare ─────────────────────────

interface Item {
  id: string;
  code: string;
  name: string;
  direction: string;
  section: string;
  is_target: boolean;
  is_active: boolean;
}
const DIR: Record<string, string> = {
  in: "încasări",
  out: "plăți",
  both: "ambele",
};
const SEC: Record<string, string> = {
  operating: "operațională",
  investing: "investițională",
  financing: "financiară",
};

export function CashFlowItemsScreen() {
  const { base, allowed } = useBase();
  const [rows, setRows] = useState<Item[]>([]);
  const [f, setF] = useState({
    code: "",
    name: "",
    direction: "both",
    section: "operating",
    is_target: false,
  });
  const { busy, error, info, run } = useAction();
  const load = useCallback(
    () =>
      api<Item[]>(`${base}/cash-flow-items`)
        .then(setRows)
        .catch(() => {}),
    [base],
  );
  useEffect(() => {
    load();
  }, [load]);
  const add = () =>
    run(async () => {
      await api(`${base}/cash-flow-items`, {
        method: "POST",
        body: { ...f, code: f.code.trim(), name: f.name.trim() },
      });
      setF({ ...f, code: "", name: "" });
      await load();
      return "Articolul a fost adăugat.";
    });
  const toggle = (i: Item) =>
    run(async () => {
      await api(`${base}/cash-flow-items/${i.id}`, {
        method: "PUT",
        body: { ...i, is_active: !i.is_active },
      });
      await load();
    });
  return (
    <>
      <h1>Articole de mișcare a mijloacelor financiare</h1>
      <Messages error={error} info={info} />
      <table className="grid">
        <thead>
          <tr>
            <th>Cod</th>
            <th>Denumire</th>
            <th>Se folosește la</th>
            <th>Activitate</th>
            <th>Sursă țintă</th>
            <th>Activ</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((i) => (
            <tr key={i.id}>
              <td>{i.code}</td>
              <td>{i.name}</td>
              <td>{DIR[i.direction]}</td>
              <td>{SEC[i.section]}</td>
              <td>{i.is_target ? "da" : ""}</td>
              <td>
                {allowed ? (
                  <input
                    type="checkbox"
                    checked={i.is_active}
                    disabled={busy}
                    onChange={() => toggle(i)}
                    aria-label={`Activ ${i.code}`}
                  />
                ) : i.is_active ? (
                  "da"
                ) : (
                  "nu"
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {allowed && (
        <div className="form">
          <label htmlFor="ci-code">Cod</label>
          <input
            id="ci-code"
            value={f.code}
            onChange={(e) => setF({ ...f, code: e.target.value })}
          />
          <label htmlFor="ci-name">Denumire</label>
          <input
            id="ci-name"
            value={f.name}
            onChange={(e) => setF({ ...f, name: e.target.value })}
          />
          <label htmlFor="ci-dir">Se folosește la</label>
          <select
            id="ci-dir"
            value={f.direction}
            onChange={(e) => setF({ ...f, direction: e.target.value })}
          >
            {Object.entries(DIR).map(([k, v]) => (
              <option key={k} value={k}>
                {v}
              </option>
            ))}
          </select>
          <label htmlFor="ci-sec">Activitate</label>
          <select
            id="ci-sec"
            value={f.section}
            onChange={(e) => setF({ ...f, section: e.target.value })}
          >
            {Object.entries(SEC).map(([k, v]) => (
              <option key={k} value={k}>
                {v}
              </option>
            ))}
          </select>
          <label htmlFor="ci-t">Sursă țintă (ONG)</label>
          <input
            id="ci-t"
            type="checkbox"
            checked={f.is_target}
            onChange={(e) => setF({ ...f, is_target: e.target.checked })}
          />
          <div className="bar">
            <button
              className="b primary"
              disabled={busy || !f.code.trim() || !f.name.trim()}
              onClick={add}
            >
              Adaugă articol
            </button>
          </div>
        </div>
      )}
    </>
  );
}

// ───────────────────────── registru de casă ─────────────────────────

interface CashEntry {
  document_id: string;
  doc_number: string | null;
  party: string | null;
  corr_account: string;
  amount: string;
}
interface CashDay {
  day: string;
  opening: string;
  receipts: CashEntry[];
  payments: CashEntry[];
  total_receipts: string;
  total_payments: string;
  closing: string;
}
interface CashBook {
  currency: string;
  opening: string;
  closing: string;
  days: CashDay[];
}

export function CashBookScreen() {
  const { base } = useBase();
  const [from, setFrom] = useState(monthStart());
  const [to, setTo] = useState(today());
  const [cur, setCur] = useState("MDL");
  const [data, setData] = useState<CashBook | null>(null);
  const { error, run } = useAction();
  const load = useCallback(
    () =>
      run(async () => {
        setData(
          await api<CashBook>(
            `${base}/cash-book?date_from=${from}&date_to=${to}&currency=${cur}`,
          ),
        );
      }),
    [base, from, to, cur, run],
  );
  useEffect(() => {
    load();
  }, [load]);
  return (
    <>
      <h1>Registru de casă</h1>
      <Messages error={error} info={null} />
      <Period from={from} to={to} setFrom={setFrom} setTo={setTo} />
      <div className="bar">
        <label>
          Valuta{" "}
          <select value={cur} onChange={(e) => setCur(e.target.value)}>
            {["MDL", "EUR", "USD", "RON", "UAH", "RUB", "GBP"].map((c) => (
              <option key={c}>{c}</option>
            ))}
          </select>
        </label>
        <button
          className="b"
          onClick={() =>
            openFile(
              `${base}/cash-book/print?date_from=${from}&date_to=${to}&currency=${cur}`,
            ).catch(() => {})
          }
        >
          Formular tipărit
        </button>
      </div>
      {data && (
        <>
          <p>
            Sold la început: <b>{money(data.opening)}</b> · Sold la sfârșit:{" "}
            <b>{money(data.closing)}</b> {data.currency}
          </p>
          <table className="grid">
            <thead>
              <tr>
                <th>Data</th>
                <th>Sold început</th>
                <th>Încasări</th>
                <th>Plăți</th>
                <th>Sold sfârșit</th>
              </tr>
            </thead>
            <tbody>
              {data.days.map((d) => (
                <tr key={d.day}>
                  <td>{day(d.day)}</td>
                  <td className="num">{money(d.opening)}</td>
                  <td
                    className="num"
                    title={d.receipts
                      .map(
                        (r) => `${r.doc_number} ${r.party ?? ""} ${r.amount}`,
                      )
                      .join("\n")}
                  >
                    {money(d.total_receipts)}
                  </td>
                  <td
                    className="num"
                    title={d.payments
                      .map(
                        (r) => `${r.doc_number} ${r.party ?? ""} ${r.amount}`,
                      )
                      .join("\n")}
                  >
                    {money(d.total_payments)}
                  </td>
                  <td className="num">{money(d.closing)}</td>
                </tr>
              ))}
              {!data.days.length && (
                <tr>
                  <td colSpan={5}>Nu există operațiuni de casă în perioadă.</td>
                </tr>
              )}
            </tbody>
          </table>
        </>
      )}
    </>
  );
}

// ───────────────────────── registrul documentelor bănești ─────────────────────────

interface RegRow {
  document_id: string;
  kind: string;
  kind_label: string;
  operation_label: string | null;
  doc_number: string | null;
  doc_date: string | null;
  receipt: string;
  payment: string;
  counterparty_name: string | null;
  person_name: string | null;
  cash_flow_item: string | null;
  purpose: string | null;
  is_posted: boolean | null;
}
const TAB_OF: Record<string, string> = {
  bank_receipt: "bank_receipt",
  bank_payment: "bank_payment",
  cash_receipt: "cash_receipt",
  cash_payment: "cash_payment",
  bank_transfer: "bank_transfer",
};

export function MoneyRegisterScreen() {
  const { base } = useBase();
  const { openTab } = useShell();
  const [from, setFrom] = useState(monthStart());
  const [to, setTo] = useState(today());
  const [kind, setKind] = useState("");
  const [q, setQ] = useState("");
  const [data, setData] = useState<{
    rows: RegRow[];
    total_receipts: string;
    total_payments: string;
  } | null>(null);
  const { error, run } = useAction();
  const load = useCallback(
    () =>
      run(async () => {
        const qs = new URLSearchParams({ date_from: from, date_to: to });
        if (kind) qs.set("kind", kind);
        if (q.trim()) qs.set("q", q.trim());
        setData(await api(`${base}/register?${qs}`));
      }),
    [base, from, to, kind, q, run],
  );
  useEffect(() => {
    load();
  }, [load]);
  return (
    <>
      <h1>Registrul documentelor bănești</h1>
      <Messages error={error} info={null} />
      <Period from={from} to={to} setFrom={setFrom} setTo={setTo} />
      <div className="bar">
        <select
          value={kind}
          onChange={(e) => setKind(e.target.value)}
          aria-label="Tipul documentului"
        >
          <option value="">Toate tipurile</option>
          <option value="bank_receipt">Încasări pe cont</option>
          <option value="bank_payment">Plăți din cont</option>
          <option value="cash_receipt">Încasări numerar</option>
          <option value="cash_payment">Plăți numerar</option>
          <option value="bank_transfer">Transferuri / conversii</option>
        </select>
        <input
          placeholder="Căutare"
          value={q}
          onChange={(e) => setQ(e.target.value)}
        />
      </div>
      {data && (
        <table className="grid">
          <thead>
            <tr>
              <th>Data</th>
              <th>Nr.</th>
              <th>Tip</th>
              <th>Operațiune</th>
              <th>Partener</th>
              <th>Articol</th>
              <th>Încasare</th>
              <th>Plată</th>
              <th>Înreg.</th>
            </tr>
          </thead>
          <tbody>
            {data.rows.map((r) => (
              <tr
                key={r.document_id}
                onDoubleClick={() =>
                  openTab({
                    id: `tr:${r.document_id}`,
                    kind: "treasury-doc",
                    title: `${r.kind_label} ${r.doc_number ?? ""}`,
                    params: { kind: TAB_OF[r.kind], documentId: r.document_id },
                  } as never)
                }
              >
                <td>{day(r.doc_date)}</td>
                <td>{r.doc_number}</td>
                <td>{r.kind_label}</td>
                <td>{r.operation_label}</td>
                <td>{r.counterparty_name ?? r.person_name}</td>
                <td>{r.cash_flow_item}</td>
                <td className="num">
                  {Number(r.receipt) ? money(r.receipt) : ""}
                </td>
                <td className="num">
                  {Number(r.payment) ? money(r.payment) : ""}
                </td>
                <td>{r.is_posted ? "✓" : ""}</td>
              </tr>
            ))}
            <tr>
              <td colSpan={6}>
                <b>Total (MDL)</b>
              </td>
              <td className="num">
                <b>{money(data.total_receipts)}</b>
              </td>
              <td className="num">
                <b>{money(data.total_payments)}</b>
              </td>
              <td />
            </tr>
          </tbody>
        </table>
      )}
    </>
  );
}

// ───────────────────────── extras de cont ─────────────────────────

interface Stmt {
  iban: string;
  currency: string;
  opening: string;
  total_debit: string;
  total_credit: string;
  closing: string;
  rows: {
    entry_date: string;
    doc_number: string | null;
    corr_account: string;
    description: string | null;
    debit: string;
    credit: string;
  }[];
}

export function BankStatementScreen() {
  const { orgId, base } = useBase();
  const { catalogs } = useCatalogs(orgId);
  const [bank, setBank] = useState("");
  const [from, setFrom] = useState(monthStart());
  const [to, setTo] = useState(today());
  const [data, setData] = useState<Stmt | null>(null);
  useEffect(() => {
    if (!bank && catalogs.bankAccounts.length === 1)
      setBank(catalogs.bankAccounts[0].id);
  }, [bank, catalogs.bankAccounts]);
  const { error, run } = useAction();
  const load = () =>
    run(async () => {
      setData(
        await api<Stmt>(
          `${base}/bank-statement?bank_account_id=${bank}&date_from=${from}&date_to=${to}`,
        ),
      );
    });
  return (
    <>
      <h1>Extras de cont bancar</h1>
      <Messages error={error} info={null} />
      <div className="bar">
        <select
          value={bank}
          onChange={(e) => setBank(e.target.value)}
          aria-label="Cont bancar"
        >
          <option value="">— alegeți contul —</option>
          {catalogs.bankAccounts.map((b) => (
            <option key={b.id} value={b.id}>
              {b.bank_name ?? "Bancă"} {b.iban} ({b.currency})
            </option>
          ))}
        </select>
        <button className="b primary" disabled={!bank} onClick={load}>
          Generează
        </button>
      </div>
      <Period from={from} to={to} setFrom={setFrom} setTo={setTo} />
      {data && (
        <>
          <p>
            Sold inițial: <b>{money(data.opening)}</b> · Încasări:{" "}
            <b>{money(data.total_debit)}</b> · Plăți:{" "}
            <b>{money(data.total_credit)}</b> · Sold final:{" "}
            <b>{money(data.closing)}</b> (MDL)
          </p>
          <table className="grid">
            <thead>
              <tr>
                <th>Data</th>
                <th>Nr.</th>
                <th>Cont corespondent</th>
                <th>Explicații</th>
                <th>Încasări</th>
                <th>Plăți</th>
              </tr>
            </thead>
            <tbody>
              {data.rows.map((r, i) => (
                <tr key={i}>
                  <td>{day(r.entry_date)}</td>
                  <td>{r.doc_number}</td>
                  <td>{r.corr_account}</td>
                  <td>{r.description}</td>
                  <td className="num">
                    {Number(r.debit) ? money(r.debit) : ""}
                  </td>
                  <td className="num">
                    {Number(r.credit) ? money(r.credit) : ""}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
    </>
  );
}

// ───────────────────────── avansuri nejustificate ─────────────────────────

export function AdvancesScreen() {
  const { base } = useBase();
  const [on, setOn] = useState(today());
  const [rows, setRows] = useState<
    {
      person_id: string;
      person_name: string;
      account_code: string;
      balance: string;
      oldest_date: string | null;
      days_outstanding: number | null;
    }[]
  >([]);
  const { error, run } = useAction();
  useEffect(() => {
    run(async () => {
      setRows(await api(`${base}/advances-outstanding?on_date=${on}`));
    });
  }, [base, on, run]);
  return (
    <>
      <h1>Avansuri nejustificate</h1>
      <Messages error={error} info={null} />
      <div className="bar">
        <label>
          La data{" "}
          <input
            type="date"
            value={on}
            onChange={(e) => setOn(e.target.value)}
          />
        </label>
      </div>
      <table className="grid">
        <thead>
          <tr>
            <th>Persoana</th>
            <th>Cont</th>
            <th>Sold</th>
            <th>Primul avans</th>
            <th>Zile</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr
              key={`${r.person_id}${r.account_code}`}
              className={(r.days_outstanding ?? 0) > 30 ? "warn" : undefined}
            >
              <td>{r.person_name}</td>
              <td>{r.account_code}</td>
              <td className="num">{money(r.balance)}</td>
              <td>{day(r.oldest_date)}</td>
              <td className="num">{r.days_outstanding}</td>
            </tr>
          ))}
          {!rows.length && (
            <tr>
              <td colSpan={5}>Nu există avansuri nejustificate.</td>
            </tr>
          )}
        </tbody>
      </table>
    </>
  );
}

// ───────────────────────── documente bănești (bonuri, timbre) ─────────────────────────

interface MType {
  id: string;
  name: string;
  unit_value: string;
  account_id: string | null;
  is_active: boolean;
  quantity: number;
  amount: string;
}
interface Mv {
  document_id: string;
  type_name: string;
  movement: string;
  doc_number: string | null;
  doc_date: string | null;
  quantity: number;
  amount: string;
  person_name: string | null;
  series: string | null;
  is_posted: boolean | null;
}

export function MoneyDocsScreen() {
  const { orgId, base, allowed } = useBase();
  const { catalogs } = useCatalogs(orgId);
  const [types, setTypes] = useState<MType[]>([]);
  const [moves, setMoves] = useState<Mv[]>([]);
  const [persons, setPersons] = useState<{ id: string; full_name: string }[]>(
    [],
  );
  const [t, setT] = useState({ name: "", unit_value: "", account_id: "" });
  const [m, setM] = useState({
    type_id: "",
    movement: "in",
    doc_date: today(),
    quantity: "",
    series: "",
    person_id: "",
    counter_account_id: "",
  });
  const { busy, error, info, run } = useAction();
  const load = useCallback(async () => {
    setTypes(await api(`${base}/money-doc-types`));
    setMoves(await api(`${base}/money-doc-movements`));
  }, [base]);
  useEffect(() => {
    load().catch(() => {});
    api<typeof persons>(`/organizations/${orgId}/persons`).then(
      setPersons,
      () => {},
    );
  }, [load, orgId]);
  const accounts = catalogs.accounts.filter((a) => !a.is_group);

  const addType = () =>
    run(async () => {
      await api(`${base}/money-doc-types`, {
        method: "POST",
        body: {
          name: t.name.trim(),
          unit_value: t.unit_value.replace(",", ".") || "0",
          account_id: t.account_id || null,
        },
      });
      setT({ name: "", unit_value: "", account_id: "" });
      await load();
      return "Documentul bănesc a fost adăugat în nomenclatură.";
    });
  const addMove = () =>
    run(async () => {
      await api(`${base}/money-doc-movements`, {
        method: "POST",
        body: {
          ...m,
          quantity: Number(m.quantity),
          series: m.series || null,
          person_id: m.person_id || null,
          counter_account_id: m.counter_account_id || null,
        },
      });
      setM({ ...m, quantity: "", series: "" });
      await load();
      return m.movement === "in"
        ? "Intrarea a fost salvată."
        : "Eliberarea a fost salvată.";
    });
  const post = (id: string, un: boolean) =>
    run(async () => {
      await api(`${base}/money-doc-movements/${id}/${un ? "unpost" : "post"}`, {
        method: "POST",
      });
      await load();
      return un
        ? "Înregistrarea a fost anulată."
        : "Documentul a fost contabilizat.";
    });

  return (
    <>
      <h1>Documente bănești (bonuri, timbre, abonamente)</h1>
      <Messages error={error} info={info} />
      <h2>Nomenclatură și stoc</h2>
      <table className="grid">
        <thead>
          <tr>
            <th>Denumire</th>
            <th>Valoare nominală</th>
            <th>Stoc (buc.)</th>
            <th>Sumă</th>
          </tr>
        </thead>
        <tbody>
          {types.map((x) => (
            <tr key={x.id}>
              <td>{x.name}</td>
              <td className="num">{money(x.unit_value)}</td>
              <td className="num">{x.quantity}</td>
              <td className="num">{money(x.amount)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {allowed && (
        <>
          <details className="add">
            <summary>+ Document bănesc nou (în nomenclatură)</summary>
            <div className="form">
              <label htmlFor="md-n">Denumire</label>
              <input
                id="md-n"
                value={t.name}
                onChange={(e) => setT({ ...t, name: e.target.value })}
              />
              <label htmlFor="md-v">Valoare nominală</label>
              <input
                id="md-v"
                className="num"
                value={t.unit_value}
                onChange={(e) => setT({ ...t, unit_value: e.target.value })}
              />
              <label htmlFor="md-a">Cont de evidență</label>
              <select
                id="md-a"
                value={t.account_id}
                onChange={(e) => setT({ ...t, account_id: e.target.value })}
              >
                <option value="">— doar evidență cantitativă —</option>
                {accounts.map((a) => (
                  <option key={a.id} value={a.id}>
                    {a.code} {a.name}
                  </option>
                ))}
              </select>
              <div className="bar">
                <button
                  className="b"
                  disabled={busy || !t.name.trim()}
                  onClick={addType}
                >
                  Adaugă în nomenclatură
                </button>
              </div>
            </div>
          </details>
          <details className="add">
            <summary>+ Intrare / eliberare</summary>
            <div className="form">
              <label htmlFor="mm-t">Document bănesc</label>
              <select
                id="mm-t"
                value={m.type_id}
                onChange={(e) => setM({ ...m, type_id: e.target.value })}
              >
                <option value="">— alegeți —</option>
                {types.map((x) => (
                  <option key={x.id} value={x.id}>
                    {x.name}
                  </option>
                ))}
              </select>
              <label htmlFor="mm-m">Mișcare</label>
              <select
                id="mm-m"
                value={m.movement}
                onChange={(e) => setM({ ...m, movement: e.target.value })}
              >
                <option value="in">Intrare</option>
                <option value="out">Eliberare</option>
              </select>
              <label htmlFor="mm-d">Data</label>
              <input
                id="mm-d"
                type="date"
                value={m.doc_date}
                onChange={(e) => setM({ ...m, doc_date: e.target.value })}
              />
              <label htmlFor="mm-q">Cantitate</label>
              <input
                id="mm-q"
                className="num"
                value={m.quantity}
                onChange={(e) => setM({ ...m, quantity: e.target.value })}
              />
              <label htmlFor="mm-s">Seria / numerele</label>
              <input
                id="mm-s"
                value={m.series}
                onChange={(e) => setM({ ...m, series: e.target.value })}
              />
              {m.movement === "out" && (
                <>
                  <label htmlFor="mm-p">Persoana care primește *</label>
                  <select
                    id="mm-p"
                    value={m.person_id}
                    onChange={(e) => setM({ ...m, person_id: e.target.value })}
                  >
                    <option value="">— alegeți —</option>
                    {persons.map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.full_name}
                      </option>
                    ))}
                  </select>
                </>
              )}
              <label htmlFor="mm-c">
                Cont corespondent (pentru contabilizare)
              </label>
              <select
                id="mm-c"
                value={m.counter_account_id}
                onChange={(e) =>
                  setM({ ...m, counter_account_id: e.target.value })
                }
              >
                <option value="">— fără —</option>
                {accounts.map((a) => (
                  <option key={a.id} value={a.id}>
                    {a.code} {a.name}
                  </option>
                ))}
              </select>
              <div className="bar">
                <button
                  className="b primary"
                  disabled={busy || !m.type_id || !(Number(m.quantity) > 0)}
                  onClick={addMove}
                >
                  Salvează mișcarea
                </button>
              </div>
            </div>
          </details>
        </>
      )}
      <h2>Registrul documentelor bănești</h2>
      <table className="grid">
        <thead>
          <tr>
            <th>Data</th>
            <th>Nr.</th>
            <th>Document</th>
            <th>Mișcare</th>
            <th>Cant.</th>
            <th>Suma</th>
            <th>Persoana</th>
            <th>Înreg.</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {moves.map((r) => (
            <tr key={r.document_id}>
              <td>{day(r.doc_date)}</td>
              <td>{r.doc_number}</td>
              <td>{r.type_name}</td>
              <td>{r.movement === "in" ? "intrare" : "eliberare"}</td>
              <td className="num">{r.quantity}</td>
              <td className="num">{money(r.amount)}</td>
              <td>{r.person_name}</td>
              <td>{r.is_posted ? "✓" : ""}</td>
              <td>
                {allowed && (
                  <button
                    className="b"
                    disabled={busy}
                    onClick={() => post(r.document_id, Boolean(r.is_posted))}
                  >
                    {r.is_posted ? "Anulează" : "Contabilizează"}
                  </button>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </>
  );
}

// ───────────────────────── registratoare fiscale ─────────────────────────

interface Reg {
  id: string;
  name: string;
  serial_no: string;
  location: string | null;
  revenue_account_id: string | null;
  bank_account_id: string | null;
  is_active: boolean;
}
interface Z {
  document_id: string;
  register_name: string;
  report_date: string;
  report_no: string | null;
  cash_amount: string;
  card_amount: string;
  total: string;
  is_posted: boolean | null;
}

export function FiscalRegistersScreen() {
  const { orgId, base, allowed } = useBase();
  const { catalogs } = useCatalogs(orgId);
  const [regs, setRegs] = useState<Reg[]>([]);
  const [zs, setZs] = useState<Z[]>([]);
  const [r, setR] = useState({
    name: "",
    serial_no: "",
    location: "",
    revenue_account_id: "",
    bank_account_id: "",
  });
  const [z, setZ] = useState({
    register_id: "",
    report_date: today(),
    report_no: "",
    cash_amount: "",
    card_amount: "",
  });
  const { busy, error, info, run } = useAction();
  const load = useCallback(async () => {
    setRegs(await api(`${base}/fiscal-registers`));
    setZs(await api(`${base}/fiscal-reports`));
  }, [base]);
  useEffect(() => {
    load().catch(() => {});
  }, [load]);
  const accounts = catalogs.accounts.filter((a) => !a.is_group);
  const addReg = () =>
    run(async () => {
      await api(`${base}/fiscal-registers`, {
        method: "POST",
        body: {
          ...r,
          location: r.location || null,
          revenue_account_id: r.revenue_account_id || null,
          bank_account_id: r.bank_account_id || null,
        },
      });
      setR({
        name: "",
        serial_no: "",
        location: "",
        revenue_account_id: "",
        bank_account_id: "",
      });
      await load();
      return "Registratorul fiscal a fost adăugat.";
    });
  const addZ = () =>
    run(async () => {
      await api(`${base}/fiscal-reports`, {
        method: "POST",
        body: {
          ...z,
          report_no: z.report_no || null,
          cash_amount: z.cash_amount.replace(",", ".") || "0",
          card_amount: z.card_amount.replace(",", ".") || "0",
        },
      });
      setZ({ ...z, report_no: "", cash_amount: "", card_amount: "" });
      await load();
      return "Raportul Z a fost salvat.";
    });
  const post = (id: string, un: boolean) =>
    run(async () => {
      await api(`${base}/fiscal-reports/${id}/${un ? "unpost" : "post"}`, {
        method: "POST",
      });
      await load();
      return un
        ? "Înregistrarea a fost anulată."
        : "Raportul Z a fost contabilizat.";
    });
  return (
    <>
      <h1>Registratoare fiscale — rapoarte Z</h1>
      <Messages error={error} info={info} />
      <table className="grid">
        <thead>
          <tr>
            <th>Registrator</th>
            <th>Serie</th>
            <th>Locația</th>
          </tr>
        </thead>
        <tbody>
          {regs.map((x) => (
            <tr key={x.id}>
              <td>{x.name}</td>
              <td>{x.serial_no}</td>
              <td>{x.location}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {allowed && (
        <>
          <details className="add">
            <summary>+ Registrator nou</summary>
            <div className="form">
              <label htmlFor="fr-n">Denumire</label>
              <input
                id="fr-n"
                value={r.name}
                onChange={(e) => setR({ ...r, name: e.target.value })}
              />
              <label htmlFor="fr-s">Număr de serie</label>
              <input
                id="fr-s"
                value={r.serial_no}
                onChange={(e) => setR({ ...r, serial_no: e.target.value })}
              />
              <label htmlFor="fr-l">Locația</label>
              <input
                id="fr-l"
                value={r.location}
                onChange={(e) => setR({ ...r, location: e.target.value })}
              />
              <label htmlFor="fr-a">Cont venituri (Kt)</label>
              <select
                id="fr-a"
                value={r.revenue_account_id}
                onChange={(e) =>
                  setR({ ...r, revenue_account_id: e.target.value })
                }
              >
                <option value="">— alegeți —</option>
                {accounts.map((a) => (
                  <option key={a.id} value={a.id}>
                    {a.code} {a.name}
                  </option>
                ))}
              </select>
              <label htmlFor="fr-b">Cont bancar pentru plățile cu cardul</label>
              <select
                id="fr-b"
                value={r.bank_account_id}
                onChange={(e) =>
                  setR({ ...r, bank_account_id: e.target.value })
                }
              >
                <option value="">— fără —</option>
                {catalogs.bankAccounts.map((b) => (
                  <option key={b.id} value={b.id}>
                    {b.iban} ({b.currency})
                  </option>
                ))}
              </select>
              <div className="bar">
                <button
                  className="b"
                  disabled={busy || !r.name.trim() || !r.serial_no.trim()}
                  onClick={addReg}
                >
                  Adaugă registrator
                </button>
              </div>
            </div>
          </details>
          <details className="add">
            <summary>+ Raport Z nou</summary>
            <div className="form">
              <label htmlFor="z-r">Registrator</label>
              <select
                id="z-r"
                value={z.register_id}
                onChange={(e) => setZ({ ...z, register_id: e.target.value })}
              >
                <option value="">— alegeți —</option>
                {regs.map((x) => (
                  <option key={x.id} value={x.id}>
                    {x.name} ({x.serial_no})
                  </option>
                ))}
              </select>
              <label htmlFor="z-d">Data</label>
              <input
                id="z-d"
                type="date"
                value={z.report_date}
                onChange={(e) => setZ({ ...z, report_date: e.target.value })}
              />
              <label htmlFor="z-n">Nr. raport Z</label>
              <input
                id="z-n"
                value={z.report_no}
                onChange={(e) => setZ({ ...z, report_no: e.target.value })}
              />
              <label htmlFor="z-c">Numerar</label>
              <input
                id="z-c"
                className="num"
                value={z.cash_amount}
                onChange={(e) => setZ({ ...z, cash_amount: e.target.value })}
              />
              <label htmlFor="z-k">Card</label>
              <input
                id="z-k"
                className="num"
                value={z.card_amount}
                onChange={(e) => setZ({ ...z, card_amount: e.target.value })}
              />
              <div className="bar">
                <button
                  className="b primary"
                  disabled={busy || !z.register_id}
                  onClick={addZ}
                >
                  Salvează raportul Z
                </button>
              </div>
            </div>
          </details>
        </>
      )}
      <table className="grid">
        <thead>
          <tr>
            <th>Data</th>
            <th>Nr.</th>
            <th>Registrator</th>
            <th>Numerar</th>
            <th>Card</th>
            <th>Total</th>
            <th>Înreg.</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {zs.map((x) => (
            <tr key={x.document_id}>
              <td>{day(x.report_date)}</td>
              <td>{x.report_no}</td>
              <td>{x.register_name}</td>
              <td className="num">{money(x.cash_amount)}</td>
              <td className="num">{money(x.card_amount)}</td>
              <td className="num">{money(x.total)}</td>
              <td>{x.is_posted ? "✓" : ""}</td>
              <td>
                {allowed && (
                  <button
                    className="b"
                    disabled={busy}
                    onClick={() => post(x.document_id, Boolean(x.is_posted))}
                  >
                    {x.is_posted ? "Anulează" : "Contabilizează"}
                  </button>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </>
  );
}

// ───────────────────────── mișcarea mijloacelor financiare pe articole ─────────────────────────

export function CashFlowReportScreen() {
  const { base } = useBase();
  const [from, setFrom] = useState(monthStart());
  const [to, setTo] = useState(today());
  const [data, setData] = useState<{
    rows: {
      name: string;
      code: string | null;
      is_target: boolean;
      receipts: string;
      payments: string;
    }[];
    total_receipts: string;
    total_payments: string;
    net: string;
  } | null>(null);
  const { error, run } = useAction();
  useEffect(() => {
    run(async () => {
      setData(
        await api(`${base}/cash-flow-report?date_from=${from}&date_to=${to}`),
      );
    });
  }, [base, from, to, run]);
  return (
    <>
      <h1>Mișcarea mijloacelor financiare pe articole</h1>
      <Messages error={error} info={null} />
      <Period from={from} to={to} setFrom={setFrom} setTo={setTo} />
      {data && (
        <table className="grid">
          <thead>
            <tr>
              <th>Cod</th>
              <th>Articol</th>
              <th>Încasări</th>
              <th>Plăți</th>
            </tr>
          </thead>
          <tbody>
            {data.rows.map((r, i) => (
              <tr key={i}>
                <td>{r.code}</td>
                <td>
                  {r.name}
                  {r.is_target ? " (sursă țintă)" : ""}
                </td>
                <td className="num">{money(r.receipts)}</td>
                <td className="num">{money(r.payments)}</td>
              </tr>
            ))}
            <tr>
              <td colSpan={2}>
                <b>Total · variație netă {money(data.net)}</b>
              </td>
              <td className="num">
                <b>{money(data.total_receipts)}</b>
              </td>
              <td className="num">
                <b>{money(data.total_payments)}</b>
              </td>
            </tr>
          </tbody>
        </table>
      )}
    </>
  );
}
