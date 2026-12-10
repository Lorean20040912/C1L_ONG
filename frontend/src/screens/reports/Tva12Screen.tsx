import { useCallback, useEffect, useState } from "react";
import { api, apiDownload } from "../../api/client";
import { monthPeriod } from "../../api/payroll";
import { day, money } from "../../lib/format";
import { useAction } from "../../lib/useAction";
import { POSTING_ROLES, can, useShell } from "../../shell/tabs";
import { Messages } from "../admin/Messages";

interface Annex {
  tin: string;
  date: string;
  series: string;
  number: string;
  base: string;
  vat: string;
}
interface Tva12Preview {
  year: number;
  month: number;
  rows: { code: string; label: string; base: string | null; vat: string }[];
  checks: { message: string; ok: boolean; expected: string; actual: string }[];
  warnings: string[];
  received: Annex[];
  issued: Annex[];
  balanced: boolean;
}

function AnnexTable({ title, tinLabel, rows }: { title: string; tinLabel: string; rows: Annex[] }) {
  return (
    <section>
      <h2>
        {title} ({rows.length})
      </h2>
      {rows.length === 0 ? (
        <p className="muted">Nicio factură în perioadă.</p>
      ) : (
        <table>
          <thead>
            <tr>
              <th>Nr.</th>
              <th>{tinLabel}</th>
              <th>Data</th>
              <th>Seria / numărul</th>
              <th>Valoarea fără TVA</th>
              <th>TVA</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r, i) => (
              <tr key={`${r.series}${r.number}${i}`}>
                <td>{i + 1}</td>
                <td>{r.tin}</td>
                <td>{day(r.date)}</td>
                <td>
                  {r.series} {r.number}
                </td>
                <td style={{ textAlign: "right" }}>{money(r.base)}</td>
                <td style={{ textAlign: "right" }}>{money(r.vat)}</td>
              </tr>
            ))}
            <tr>
              <th colSpan={4}>Total</th>
              <th style={{ textAlign: "right" }}>{money(rows.reduce((s, r) => s + Number(r.base), 0))}</th>
              <th style={{ textAlign: "right" }}>{money(rows.reduce((s, r) => s + Number(r.vat), 0))}</th>
            </tr>
          </tbody>
        </table>
      )}
    </section>
  );
}

/** TVA12 — declarația lunară cu privire la TVA: generată din registrele TVA (facturi fiscale, proporție, reglementare), XML windows-1251. */
export function Tva12Screen({ period: initial }: { period?: string }) {
  const { orgId, role } = useShell();
  const [period, setPeriod] = useState(initial ?? monthPeriod());
  const [data, setData] = useState<Tva12Preview | null>(null);
  const { busy, error, info, run } = useAction();
  const [year, month] = period.split("-").map(Number);
  const base = `/organizations/${orgId}/reports`;
  const failed = data?.checks.filter((c) => !c.ok) ?? [];

  const load = useCallback(() => {
    setData(null);
    run(async () => setData(await api<Tva12Preview>(`${base}/tva12/preview?year=${year}&month=${month}`)));
  }, [base, year, month, run]);
  useEffect(load, [load]);

  const xml = () =>
    run(async () => {
      await apiDownload(`${base}/tva12.xml?year=${year}&month=${month}`, `tva12_${year}-${String(month).padStart(2, "0")}.xml`);
      return "Fișierul TVA12 (XML, windows-1251) a fost generat";
    });

  return (
    <>
      <h1>TVA12 — declarația cu privire la TVA</h1>
      <Messages error={error} info={info} />
      <p>
        Cifrele vin din registrul facturilor fiscale înregistrate (Contabilizarea fiscală TVA): facturile lunii sau cele cu „luna declarației”
        indicată, proporția și reglementarea. Rândurile fără corespondent confirmat în exemplul fiscului rămân goale.
      </p>
      <div className="bar">
        <label htmlFor="tva12-period" className="muted">
          Luna
        </label>
        <input id="tva12-period" type="month" value={period} onChange={(e) => setPeriod(e.target.value)} />
        <button className="b primary" disabled={busy || !can(role, POSTING_ROLES)} onClick={xml}>
          Descarcă XML
        </button>
        <button className="b" disabled={busy} onClick={load}>
          Recalculează
        </button>
      </div>
      {data && (
        <>
          {data.warnings.map((w) => (
            <div key={w} role="alert" className="msg">
              Atenție: {w}
            </div>
          ))}
          <section>
            <h2>Tabelul 1 — rândurile declarației</h2>
            <table>
              <thead>
                <tr>
                  <th>Rând</th>
                  <th>Indicator</th>
                  <th>Baza</th>
                  <th>TVA</th>
                </tr>
              </thead>
              <tbody>
                {data.rows.map((r) => (
                  <tr key={r.code}>
                    <td>{r.code}</td>
                    <td>{r.label}</td>
                    <td style={{ textAlign: "right" }}>{r.base === null ? "" : money(r.base)}</td>
                    <td style={{ textAlign: "right" }}>{money(r.vat)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </section>
          <section>
            <h2>Sume de control</h2>
            <p>{failed.length === 0 ? "Toate sumele de control se potrivesc." : `${failed.length} verificări nu se potrivesc:`}</p>
            {failed.length > 0 && (
              <ul>
                {failed.map((c) => (
                  <li key={c.message}>
                    {c.message} (așteptat {money(c.expected)}, calculat {money(c.actual)})
                  </li>
                ))}
              </ul>
            )}
          </section>
          <AnnexTable title="Anexa — facturi primite" tinLabel="IDNO furnizor" rows={data.received} />
          <AnnexTable title="Anexa — facturi eliberate" tinLabel="IDNO cumpărător" rows={data.issued} />
        </>
      )}
    </>
  );
}
