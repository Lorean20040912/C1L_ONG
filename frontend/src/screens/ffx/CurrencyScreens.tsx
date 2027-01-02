import { useCallback, useEffect, useState } from "react";
import { api } from "../../api/client";
import type { FfxDocument, RevaluationPlan } from "../../api/ffx";
import { useCatalogs } from "../../catalog/useCatalogs";
import { day, money, today } from "../../lib/format";
import { useAction } from "../../lib/useAction";
import { POSTING_ROLES, can, useShell } from "../../shell/tabs";
import { Messages, ReadOnlyNote } from "../admin/Messages";
import { DocumentsTable, EntriesTable, FunderSelect, decimal } from "./common";

/** Intrarea finanțării de la finanțator: în cont valutar Dt 243 — Kt 537 (valuta × cursul BNM), în cont curent Dt 242 — Kt 537. */
export function FundingReceipt() {
  const { orgId, role } = useShell();
  const { catalogs } = useCatalogs(orgId);
  const [funder, setFunder] = useState("");
  const [date, setDate] = useState(today());
  const [currency, setCurrency] = useState("EUR");
  const [amount, setAmount] = useState("");
  const [rate, setRate] = useState("");
  const [bank, setBank] = useState("");
  const [grant, setGrant] = useState("");
  const [source, setSource] = useState("537");
  const [last, setLast] = useState<FfxDocument | null>(null);
  const [reload, setReload] = useState(0);
  const { busy, error, info, run } = useAction();
  const editable = can(role, POSTING_ROLES);
  const foreign = currency.trim().toUpperCase() !== "MDL";
  const banks = catalogs.bankAccounts.filter(
    (b) => b.currency === currency.trim().toUpperCase(),
  );

  const save = () =>
    run(async () => {
      if (!funder) throw new Error("Alegeți finanțatorul");
      if (!decimal(amount) || Number(decimal(amount)) <= 0)
        throw new Error("Indicați suma");
      const send = (force: boolean) =>
        api<FfxDocument>(`/organizations/${orgId}/ffx/funding-receipts`, {
          method: "POST",
          body: {
            funder_id: funder,
            doc_date: date,
            currency: currency.trim().toUpperCase(),
            amount: decimal(amount),
            rate: foreign && rate.trim() ? decimal(rate) : null,
            bank_account_id: bank || null,
            grant_id: grant || null,
            source_account: source,
            force,
          },
        });
      let doc: FfxDocument;
      try {
        doc = await send(false);
      } catch (e) {
        const msg = (e as Error).message;
        if (!msg.includes("Înregistrează oricum") || !window.confirm(msg))
          throw e;
        doc = await send(true);
      }
      setLast(doc);
      setReload((n) => n + 1);
      setAmount("");
      return `Documentul ${doc.doc_number} a fost înregistrat: ${money(doc.amount)} lei.`;
    });

  return (
    <>
      <h1>Intrare de finanțare</h1>
      <ReadOnlyNote
        show={!editable}
        what="documentele le înregistrează contabilul sau contabilul-șef"
      />
      <Messages error={error} info={info} />
      {editable && (
        <section>
          <div className="form">
            <label htmlFor="r-funder">Finanțator</label>
            <FunderSelect id="r-funder" value={funder} onChange={setFunder} />
            <label htmlFor="r-date">Data</label>
            <input
              id="r-date"
              type="date"
              value={date}
              onChange={(e) => setDate(e.target.value)}
            />
            <label htmlFor="r-cur">Valuta</label>
            <input
              id="r-cur"
              value={currency}
              maxLength={3}
              onChange={(e) => setCurrency(e.target.value.toUpperCase())}
            />
            <label htmlFor="r-amount">Suma în {currency || "valută"}</label>
            <input
              id="r-amount"
              className="num"
              inputMode="decimal"
              value={amount}
              onChange={(e) => setAmount(e.target.value)}
            />
            {foreign && (
              <>
                <label htmlFor="r-rate">
                  Cursul BNM (gol = cursul din „Curs BNM”)
                </label>
                <input
                  id="r-rate"
                  className="num"
                  inputMode="decimal"
                  value={rate}
                  onChange={(e) => setRate(e.target.value)}
                />
              </>
            )}
            <label htmlFor="r-bank">Contul bancar</label>
            <select
              id="r-bank"
              value={bank}
              onChange={(e) => setBank(e.target.value)}
            >
              <option value="">
                {foreign ? "— 243 implicit —" : "— 242 implicit —"}
              </option>
              {banks.map((b) => (
                <option key={b.id} value={b.id}>
                  {b.bank_name} {b.iban}
                </option>
              ))}
            </select>
            <label htmlFor="r-grant">Proiect (opțional)</label>
            <select
              id="r-grant"
              value={grant}
              onChange={(e) => setGrant(e.target.value)}
            >
              <option value="">—</option>
              {catalogs.grants.map((g) => (
                <option key={g.id} value={g.id}>
                  {g.code} {g.title}
                </option>
              ))}
            </select>
            <label htmlFor="r-source">Sursa</label>
            <select
              id="r-source"
              value={source}
              onChange={(e) => setSource(e.target.value)}
            >
              <option value="537">537 — curentă</option>
              <option value="425">425 — pe termen lung</option>
            </select>
          </div>
          <div className="bar">
            <button className="b primary" onClick={save} disabled={busy}>
              Înregistrează
            </button>
          </div>
          {last && <EntriesTable entries={last.entries} />}
        </section>
      )}
      <DocumentsTable
        kind="funding_receipt"
        reloadKey={reload}
        columns="funding"
      />
    </>
  );
}

/** Trecere / vânzare valută: Dt 242 — Kt 243; diferența de curs rămâne pe finanțator în 537. */
export function CurrencySale() {
  const { orgId, role } = useShell();
  const { catalogs } = useCatalogs(orgId);
  const [funder, setFunder] = useState("");
  const [date, setDate] = useState(today());
  const [currency, setCurrency] = useState("EUR");
  const [amount, setAmount] = useState("");
  const [received, setReceived] = useState("");
  const [bank, setBank] = useState("");
  const [last, setLast] = useState<FfxDocument | null>(null);
  const [reload, setReload] = useState(0);
  const { busy, error, info, run } = useAction();
  const editable = can(role, POSTING_ROLES);
  const banks = catalogs.bankAccounts.filter((b) => b.currency === "MDL");

  const save = () =>
    run(async () => {
      if (!funder) throw new Error("Alegeți finanțatorul");
      const doc = await api<FfxDocument>(
        `/organizations/${orgId}/ffx/currency-sales`,
        {
          method: "POST",
          body: {
            funder_id: funder,
            doc_date: date,
            currency: currency.trim().toUpperCase(),
            currency_amount: decimal(amount),
            received_amount: decimal(received),
            bank_account_id: bank || null,
          },
        },
      );
      setLast(doc);
      setReload((n) => n + 1);
      const diff = Number(doc.received_amount) - Number(doc.book_amount);
      return diff === 0
        ? "Documentul a fost înregistrat, fără diferență de curs."
        : `Documentul a fost înregistrat; diferența de curs ${diff < 0 ? "(pierdere)" : "(câștig)"}: ${money(Math.abs(diff))} lei, pe finanțator în 537.`;
    });

  return (
    <>
      <h1>Trecere / vânzare valută</h1>
      <ReadOnlyNote
        show={!editable}
        what="documentele le înregistrează contabilul sau contabilul-șef"
      />
      <Messages error={error} info={info} />
      {editable && (
        <section>
          <div className="form">
            <label htmlFor="s-funder">Finanțator</label>
            <FunderSelect id="s-funder" value={funder} onChange={setFunder} />
            <label htmlFor="s-date">Data</label>
            <input
              id="s-date"
              type="date"
              value={date}
              onChange={(e) => setDate(e.target.value)}
            />
            <label htmlFor="s-cur">Valuta vândută</label>
            <input
              id="s-cur"
              value={currency}
              maxLength={3}
              onChange={(e) => setCurrency(e.target.value.toUpperCase())}
            />
            <label htmlFor="s-amount">Suma în valută</label>
            <input
              id="s-amount"
              className="num"
              inputMode="decimal"
              value={amount}
              onChange={(e) => setAmount(e.target.value)}
            />
            <label htmlFor="s-received">Lei încasați în cont</label>
            <input
              id="s-received"
              className="num"
              inputMode="decimal"
              value={received}
              onChange={(e) => setReceived(e.target.value)}
            />
            <label htmlFor="s-bank">Contul în lei</label>
            <select
              id="s-bank"
              value={bank}
              onChange={(e) => setBank(e.target.value)}
            >
              <option value="">— 242 implicit —</option>
              {banks.map((b) => (
                <option key={b.id} value={b.id}>
                  {b.bank_name} {b.iban}
                </option>
              ))}
            </select>
          </div>
          <div className="hint">
            Valoarea contabilă a valutei se ia din soldul finanțatorului pe 243.
            Dacă încasați mai puțin — pierdere Dt 537 — Kt 243; mai mult —
            câștig Dt 242 — Kt 537.
          </div>
          <div className="bar">
            <button className="b primary" onClick={save} disabled={busy}>
              Înregistrează
            </button>
          </div>
          {last && <EntriesTable entries={last.entries} />}
        </section>
      )}
      <DocumentsTable kind="currency_sale" reloadKey={reload} columns="sale" />
    </>
  );
}

/** Reevaluarea lunară a soldurilor valutare pe finanțator (diferența rămâne în 537). */
export function Revaluation() {
  const { orgId, role } = useShell();
  const now = new Date();
  const [year, setYear] = useState(now.getFullYear());
  const [month, setMonth] = useState(now.getMonth() + 1);
  const [plan, setPlan] = useState<RevaluationPlan | null>(null);
  const [reload, setReload] = useState(0);
  const { busy, error, info, run, setError } = useAction();
  const editable = can(role, POSTING_ROLES);
  const base = `/organizations/${orgId}/ffx`;

  const load = useCallback(() => {
    setError(null);
    api<RevaluationPlan>(
      `${base}/revaluations/plan?year=${year}&month=${month}`,
    )
      .then(setPlan)
      .catch((e: Error) => setError(e.message));
  }, [base, year, month, setError]);
  useEffect(load, [load, reload]);

  const post = () =>
    run(async () => {
      await api(`${base}/revaluations`, {
        method: "POST",
        body: { year, month },
      });
      setReload((n) => n + 1);
      return "Reevaluarea a fost înregistrată.";
    });

  return (
    <>
      <h1>Reevaluarea lunară a valutei</h1>
      <ReadOnlyNote
        show={!editable}
        what="documentele le înregistrează contabilul sau contabilul-șef"
      />
      <Messages error={error} info={info} />
      <div className="form">
        <label htmlFor="v-year">Anul</label>
        <input
          id="v-year"
          type="number"
          value={year}
          onChange={(e) => setYear(Number(e.target.value))}
        />
        <label htmlFor="v-month">Luna</label>
        <input
          id="v-month"
          type="number"
          min={1}
          max={12}
          value={month}
          onChange={(e) => setMonth(Number(e.target.value))}
        />
      </div>
      {plan && (
        <>
          {plan.errors.map((e) => (
            <div className="error" key={e}>
              {e}
            </div>
          ))}
          <table className="grid">
            <thead>
              <tr>
                {plan.rows.some((r) => r.funder_code) && <th>Finanțator</th>}
                <th>Valuta</th>
                <th className="num">Sold valută</th>
                <th className="num">Curs BNM</th>
                <th className="num">În contabilitate</th>
                <th className="num">Reevaluat</th>
                <th className="num">Diferența</th>
                <th>Dt / Kt</th>
              </tr>
            </thead>
            <tbody>
              {plan.rows.map((r) => (
                <tr key={r.funder_id + r.currency}>
                  {plan.rows.some((x) => x.funder_code) && (
                    <td>{r.funder_code}</td>
                  )}
                  <td>{r.currency}</td>
                  <td className="num">{money(r.currency_balance)}</td>
                  <td className="num">{r.rate}</td>
                  <td className="num">{money(r.book_mdl)}</td>
                  <td className="num">{money(r.revalued_mdl)}</td>
                  <td className="num">{money(r.difference)}</td>
                  <td>
                    {r.debit_account} — {r.credit_account}
                  </td>
                </tr>
              ))}
              {plan.rows.length === 0 && (
                <tr>
                  <td colSpan={8} className="muted">
                    Nu sunt diferențe de reevaluat la {day(plan.entry_date)}.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
          {editable && (
            <div className="bar">
              <button
                className="b primary"
                onClick={post}
                disabled={
                  busy ||
                  plan.rows.length === 0 ||
                  plan.existing_document_id !== null
                }
              >
                Înregistrează reevaluarea
              </button>
              {plan.existing_document_id && (
                <span className="muted">
                  {" "}
                  Documentul lunii există; anulați-l mai jos pentru a-l reface.
                </span>
              )}
            </div>
          )}
        </>
      )}
      <DocumentsTable kind="revaluation" reloadKey={reload} columns="period" />
    </>
  );
}
