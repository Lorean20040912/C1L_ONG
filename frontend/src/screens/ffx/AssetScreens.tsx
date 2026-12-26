import { useCallback, useEffect, useState } from "react";
import { api } from "../../api/client";
import type { AmortizationPlan, FfxDocument } from "../../api/ffx";
import type { FixedAsset } from "../../api/types";
import { day, money, today } from "../../lib/format";
import { useAction } from "../../lib/useAction";
import { POSTING_ROLES, can, useShell } from "../../shell/tabs";
import { Messages, ReadOnlyNote } from "../admin/Messages";
import { DocumentsTable, EntriesTable, FunderSelect, decimal } from "./common";

type AssetRow = FixedAsset & {
  depreciation_rate: string | null;
  fund_managed: boolean | null;
  funder_id: string | null;
};

function useAssets(reload: number) {
  const { orgId } = useShell();
  const [assets, setAssets] = useState<AssetRow[]>([]);
  useEffect(() => {
    api<AssetRow[]>(`/organizations/${orgId}/fixed-assets`)
      .then(setAssets)
      .catch(() => setAssets([]));
  }, [orgId, reload]);
  return assets;
}

/** Actul de dare în exploatare (obligatoriu): Dt 123.5 — Kt 121.3 și, concomitent, formarea fondului: Dt 537 (finanțator) — Kt 341. */
export function CommissioningAct() {
  const { orgId, role } = useShell();
  const [reload, setReload] = useState(0);
  const assets = useAssets(reload).filter(
    (a) =>
      a.status === "suspended" || (a.status === "in_use" && !a.fund_managed),
  );
  const [assetId, setAssetId] = useState("");
  const [funder, setFunder] = useState("");
  const [date, setDate] = useState(today());
  const [rate, setRate] = useState("");
  const [source, setSource] = useState("537");
  const [last, setLast] = useState<FfxDocument | null>(null);
  const { busy, error, info, run } = useAction();
  const editable = can(role, POSTING_ROLES);
  const selected = assets.find((a) => a.id === assetId);

  const save = () =>
    run(async () => {
      if (!assetId) throw new Error("Alegeți mijlocul fix");
      if (!funder)
        throw new Error(
          "Alegeți finanțatorul (fondul de imobilizări se formează pe el)",
        );
      const norm = rate.trim() ? decimal(rate) : selected?.depreciation_rate;
      if (!norm) throw new Error("Stabiliți norma anuală de amortizare (%)");
      const doc = await api<FfxDocument>(
        `/organizations/${orgId}/ffx/commissioning-acts`,
        {
          method: "POST",
          body: {
            fixed_asset_id: assetId,
            act_date: date,
            funder_id: funder,
            depreciation_rate: norm,
            source_account: source,
          },
        },
      );
      setLast(doc);
      setAssetId("");
      setRate("");
      setReload((n) => n + 1);
      return `Actul ${doc.doc_number} a fost întocmit; fondul de imobilizări s-a format în aceeași sumă (${money(doc.amount)} lei).`;
    });

  return (
    <>
      <h1>Act de dare în exploatare</h1>
      <ReadOnlyNote
        show={!editable}
        what="actul îl întocmește contabilul sau contabilul-șef"
      />
      <Messages error={error} info={info} />
      {editable && (
        <section>
          <div className="form">
            <label htmlFor="a-asset">Mijlocul fix (din 121.3)</label>
            <select
              id="a-asset"
              value={assetId}
              onChange={(e) => setAssetId(e.target.value)}
            >
              <option value="">— alegeți —</option>
              {assets.map((a) => (
                <option key={a.id} value={a.id}>
                  {a.inventory_no} {a.name} ({money(a.initial_cost)})
                </option>
              ))}
            </select>
            <label htmlFor="a-date">Data actului</label>
            <input
              id="a-date"
              type="date"
              value={date}
              max={today()}
              onChange={(e) => setDate(e.target.value)}
            />
            <label htmlFor="a-funder">Finanțator (fond de imobilizări)</label>
            <FunderSelect id="a-funder" value={funder} onChange={setFunder} />
            <label htmlFor="a-rate">Norma de amortizare, % pe an</label>
            <input
              id="a-rate"
              className="num"
              inputMode="decimal"
              value={rate}
              placeholder={
                selected?.depreciation_rate
                  ? String(Number(selected.depreciation_rate))
                  : "ex. 20"
              }
              onChange={(e) => setRate(e.target.value)}
            />
            <label htmlFor="a-source">Sursa fondului</label>
            <select
              id="a-source"
              value={source}
              onChange={(e) => setSource(e.target.value)}
            >
              <option value="537">537 — curentă</option>
              <option value="425">425 — pe termen lung</option>
            </select>
          </div>
          <div className="hint">
            Se înregistrează împreună: Dt 123.5 — Kt 121.3 (analitica pe obiect)
            și Dt {source} (finanțator) — Kt 341, aceeași sumă. Norma se
            păstrează în fișa mijlocului fix. Amortizarea începe din luna
            următoare.
          </div>
          {assets.length === 0 && (
            <div className="hint">
              Nu sunt mijloace fixe intrate în 121.3 în așteptarea actului.
            </div>
          )}
          <div className="bar">
            <button
              className="b primary"
              onClick={save}
              disabled={busy || !assetId}
            >
              Întocmește actul
            </button>
          </div>
          {last && <EntriesTable entries={last.entries} />}
        </section>
      )}
      <DocumentsTable
        kind="commissioning_act"
        reloadKey={reload}
        columns="asset"
      />
    </>
  );
}

/** Formarea fondului de imobilizări (Dt 537 finanțator — Kt 341) pentru un obiect la care fondul lipsește sau e incomplet. */
export function FundFormation() {
  const { orgId, role } = useShell();
  const [reload, setReload] = useState(0);
  const assets = useAssets(reload).filter(
    (a) => a.fund_managed && a.status !== "written_off",
  );
  const [assetId, setAssetId] = useState("");
  const [funder, setFunder] = useState("");
  const [date, setDate] = useState(today());
  const [amount, setAmount] = useState("");
  const [last, setLast] = useState<FfxDocument | null>(null);
  const { busy, error, info, run } = useAction();
  const editable = can(role, POSTING_ROLES);

  const save = () =>
    run(async () => {
      if (!assetId || !funder)
        throw new Error("Alegeți mijlocul fix și finanțatorul");
      const doc = await api<FfxDocument>(
        `/organizations/${orgId}/ffx/fund-formations`,
        {
          method: "POST",
          body: {
            fixed_asset_id: assetId,
            doc_date: date,
            funder_id: funder,
            amount: amount.trim() ? decimal(amount) : null,
          },
        },
      );
      setLast(doc);
      setAmount("");
      setReload((n) => n + 1);
      return `Documentul ${doc.doc_number} a fost înregistrat: ${money(doc.amount)} lei.`;
    });

  return (
    <>
      <h1>Formare fond de imobilizări</h1>
      <ReadOnlyNote
        show={!editable}
        what="documentele le întocmește contabilul sau contabilul-șef"
      />
      <Messages error={error} info={info} />
      {editable && (
        <section>
          <div className="form">
            <label htmlFor="ff-asset">Mijlocul fix</label>
            <select
              id="ff-asset"
              value={assetId}
              onChange={(e) => setAssetId(e.target.value)}
            >
              <option value="">— alegeți —</option>
              {assets.map((a) => (
                <option key={a.id} value={a.id}>
                  {a.inventory_no} {a.name} ({money(a.initial_cost)})
                </option>
              ))}
            </select>
            <label htmlFor="ff-date">Data</label>
            <input
              id="ff-date"
              type="date"
              value={date}
              onChange={(e) => setDate(e.target.value)}
            />
            <label htmlFor="ff-funder">Finanțator</label>
            <FunderSelect id="ff-funder" value={funder} onChange={setFunder} />
            <label htmlFor="ff-amount">Suma (gol = cât lipsește)</label>
            <input
              id="ff-amount"
              className="num"
              inputMode="decimal"
              value={amount}
              onChange={(e) => setAmount(e.target.value)}
            />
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
        kind="fund_formation"
        reloadKey={reload}
        columns="asset"
      />
    </>
  );
}

/** Documentul lunar de amortizare: Dt 341 (fondul de imobilizări) — Kt 124, suma calculată din norma din fișă. */
export function MonthlyAmortization() {
  const { orgId, role } = useShell();
  const now = new Date();
  const [year, setYear] = useState(now.getFullYear());
  const [month, setMonth] = useState(now.getMonth() + 1);
  const [plan, setPlan] = useState<AmortizationPlan | null>(null);
  const [reload, setReload] = useState(0);
  const { busy, error, info, run, setError } = useAction();
  const editable = can(role, POSTING_ROLES);
  const base = `/organizations/${orgId}/ffx`;

  const load = useCallback(() => {
    setError(null);
    api<AmortizationPlan>(
      `${base}/amortizations/plan?year=${year}&month=${month}`,
    )
      .then(setPlan)
      .catch((e: Error) => setError(e.message));
  }, [base, year, month, setError]);
  useEffect(load, [load, reload]);

  const post = () =>
    run(async () => {
      await api(`${base}/amortizations`, {
        method: "POST",
        body: { year, month },
      });
      setReload((n) => n + 1);
      return "Documentul de amortizare a fost înregistrat.";
    });

  return (
    <>
      <h1>Amortizare lunară</h1>
      <ReadOnlyNote
        show={!editable}
        what="documentul îl întocmește contabilul sau contabilul-șef"
      />
      <Messages error={error} info={info} />
      <div className="form">
        <label htmlFor="m-year">Anul</label>
        <input
          id="m-year"
          type="number"
          value={year}
          onChange={(e) => setYear(Number(e.target.value))}
        />
        <label htmlFor="m-month">Luna</label>
        <input
          id="m-month"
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
                <th>Nr. inventar</th>
                <th>Denumirea</th>
                <th className="num">Valoarea</th>
                <th className="num">Norma, %</th>
                <th className="num">Amortizat până acum</th>
                <th className="num">Amortizarea lunii</th>
              </tr>
            </thead>
            <tbody>
              {plan.rows.map((r) => (
                <tr key={r.fixed_asset_id}>
                  <td>{r.inventory_no}</td>
                  <td>{r.name}</td>
                  <td className="num">{money(r.initial_cost)}</td>
                  <td className="num">
                    {r.depreciation_rate ? Number(r.depreciation_rate) : ""}
                  </td>
                  <td className="num">{money(r.accumulated_before)}</td>
                  <td className="num">{r.error ?? money(r.amount)}</td>
                </tr>
              ))}
              {plan.rows.length === 0 ? (
                <tr>
                  <td colSpan={6} className="muted">
                    Nu sunt mijloace fixe de amortizat în această lună.
                  </td>
                </tr>
              ) : (
                <tr>
                  <th colSpan={5}>Total la {day(plan.entry_date)}</th>
                  <th className="num">{money(plan.total)}</th>
                </tr>
              )}
            </tbody>
          </table>
          {editable && plan.rows.length > 0 && (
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
                Înregistrează amortizarea (Dt 341 — Kt 124)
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
      <DocumentsTable kind="amortization" reloadKey={reload} columns="period" />
    </>
  );
}
