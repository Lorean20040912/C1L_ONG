import { Fragment, useCallback, useEffect, useState } from "react";
import { api } from "../../api/client";
import type { FfxDocument, FfxEntry, Funder } from "../../api/ffx";
import { day, money } from "../../lib/format";
import { POSTING_ROLES, can, useShell } from "../../shell/tabs";

/** Finanțatorii organizației (nomenclatorul); `activeOnly` pentru listele de alegere din documente. */
export function useFunders(activeOnly = true): Funder[] {
  const { orgId } = useShell();
  const [funders, setFunders] = useState<Funder[]>([]);
  useEffect(() => {
    api<Funder[]>(`/organizations/${orgId}/funders`)
      .then((f) => setFunders(activeOnly ? f.filter((x) => x.is_active) : f))
      .catch(() => setFunders([]));
  }, [orgId, activeOnly]);
  return funders;
}

export function FunderSelect({
  id,
  value,
  onChange,
}: {
  id: string;
  value: string;
  onChange: (v: string) => void;
}) {
  const funders = useFunders();
  return (
    <select id={id} value={value} onChange={(e) => onChange(e.target.value)}>
      <option value="">— alegeți finanțatorul —</option>
      {funders.map((f) => (
        <option key={f.id} value={f.id}>
          {f.code} · {f.name}
        </option>
      ))}
    </select>
  );
}

/** Rândurile Dt/Kt ale unui document (analitica pe finanțator / obiect se vede în documentul sursă). */
export function EntriesTable({ entries }: { entries: FfxEntry[] }) {
  return (
    <table className="grid">
      <thead>
        <tr>
          <th>Data</th>
          <th>Debit</th>
          <th>Credit</th>
          <th className="num">Suma, lei</th>
          <th className="num">Valută</th>
          <th>Conținut</th>
        </tr>
      </thead>
      <tbody>
        {entries.map((e, i) => (
          <tr key={i}>
            <td>{day(e.entry_date)}</td>
            <td>{e.debit_account}</td>
            <td>{e.credit_account}</td>
            <td className="num">{money(e.amount)}</td>
            <td className="num">
              {e.currency && e.currency_amount
                ? `${money(e.currency_amount)} ${e.currency}`
                : ""}
            </td>
            <td>{e.description}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/** Lista documentelor unui tip, cu Dt/Kt la cerere și anulare; `reloadKey` o reîncarcă după un document nou. */
export function DocumentsTable({
  kind,
  reloadKey,
  columns,
}: {
  kind: string;
  reloadKey: number;
  columns: "funding" | "sale" | "asset" | "period";
}) {
  const { orgId, role } = useShell();
  const base = `/organizations/${orgId}/ffx/documents`;
  const [docs, setDocs] = useState<FfxDocument[]>([]);
  const [open, setOpen] = useState<FfxDocument | null>(null);
  const [error, setError] = useState<string | null>(null);
  const editable = can(role, POSTING_ROLES);

  const load = useCallback(() => {
    api<FfxDocument[]>(`${base}?kind=${kind}`)
      .then(setDocs)
      .catch((e: Error) => setError(e.message));
  }, [base, kind]);
  useEffect(load, [load, reloadKey]);

  const show = (d: FfxDocument) =>
    open?.id === d.id
      ? setOpen(null)
      : api<FfxDocument>(`${base}/${d.id}`)
          .then(setOpen)
          .catch((e: Error) => setError(e.message));

  const cancel = (d: FfxDocument) =>
    api(`${base}/${d.id}/cancel`, { method: "POST" })
      .then(() => {
        setOpen(null);
        setError(null);
        load();
      })
      .catch((e: Error) => setError(e.message));

  const what = (d: FfxDocument) =>
    columns === "asset"
      ? d.asset_name
      : columns === "period"
        ? `${String(d.period_month).padStart(2, "0")}.${d.period_year}`
        : d.currency && d.currency_amount
          ? `${money(d.currency_amount)} ${d.currency}${d.rate ? ` × ${d.rate}` : ""}`
          : "";

  const hasFunder = docs.some((d) => d.funder_code);
  const cols = hasFunder ? 7 : 6;

  return (
    <>
      <h2>Documente</h2>
      {error && (
        <div className="error" role="alert">
          {error}
        </div>
      )}
      <table className="grid">
        <thead>
          <tr>
            <th>Data</th>
            <th>Nr.</th>
            {hasFunder && <th>Finanțator</th>}
            <th>
              {columns === "asset"
                ? "Mijlocul fix"
                : columns === "period"
                  ? "Luna"
                  : "Valuta"}
            </th>
            <th className="num">Suma, lei</th>
            <th>Starea</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {docs.map((d) => (
            <Fragment key={d.id}>
              <tr>
                <td>{day(d.doc_date)}</td>
                <td>{d.doc_number}</td>
                {hasFunder && <td>{d.funder_code}</td>}
                <td>{what(d)}</td>
                <td className="num">{money(d.amount)}</td>
                <td>{d.status === "posted" ? "înregistrat" : "anulat"}</td>
                <td>
                  <button className="b" onClick={() => show(d)}>
                    Dt/Kt
                  </button>{" "}
                  {editable && d.status === "posted" && (
                    <button className="b" onClick={() => cancel(d)}>
                      Anulează
                    </button>
                  )}
                </td>
              </tr>
              {open?.id === d.id && (
                <tr>
                  <td colSpan={cols}>
                    <EntriesTable entries={open.entries} />
                    {open.lines.length > 0 && (
                      <ul className="muted">
                        {open.lines.map((l) => (
                          <li key={l.id}>
                            {l.description}: {money(l.amount)}
                          </li>
                        ))}
                      </ul>
                    )}
                  </td>
                </tr>
              )}
            </Fragment>
          ))}
          {docs.length === 0 && (
            <tr>
              <td colSpan={cols} className="muted">
                Nu sunt documente.
              </td>
            </tr>
          )}
        </tbody>
      </table>
    </>
  );
}

export function decimal(text: string): string {
  return text.replace(/[\s ]/g, "").replace(",", ".");
}
