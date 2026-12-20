import { useCallback, useEffect, useState } from "react";
import { api, apiDownload } from "../../api/client";
import { monthPeriod } from "../../api/payroll";
import { day, money } from "../../lib/format";
import { useAction } from "../../lib/useAction";
import { POSTING_ROLES, can, useShell } from "../../shell/tabs";
import { Note } from "../../components/Note";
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
  rows: { code: string; label: string; base: string | null; vat: string; box_base: string | null; box_vat: string | null }[];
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
      <h1>
        TVA12 — declarația cu privire la TVA
        <Note text="Cifrele vin din registrul facturilor fiscale înregistrate: facturile lunii (sau cele cu „luna declarației” indicată), proporția și reglementarea. XML-ul se încarcă în e-Cabinet SFS." />
      </h1>
      <Messages error={error} info={info} />
      <div className="bar">
        <label htmlFor="tva12-period" className="muted">
          Luna
        </label>
        <input id="tva12-period" type="month" value={period} onChange={(e) => setPeriod(e.target.value)} />
        <button className="b primary" disabled={busy || !can(role, POSTING_ROLES)} onClick={xml}>
          XML (e-Cabinet SFS)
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
            <h2>Declarația</h2>
            <table className="grid" style={{ maxWidth: 900 }}>
              <thead>
                <tr>
                  <th>Indicator</th>
                  <th style={{ width: 50 }}>№</th>
                  <th className="num">Valoarea fără TVA (lei)</th>
                  <th style={{ width: 50 }}>№</th>
                  <th className="num">Suma TVA (lei)</th>
                </tr>
              </thead>
              <tbody>
                {data.rows.map((r) => {
                  const total = ["row9t", "row15t", "row16t", "row18t"].includes(r.code);
                  return (
                    <tr key={r.code} className={total ? "total-row" : ""}>
                      <td>{r.label}</td>
                      <td className="muted">{r.box_base ?? ""}</td>
                      <td className="num">{r.base === null ? "" : money(r.base)}</td>
                      <td className="muted">{r.box_vat ?? ""}</td>
                      <td className="num">{total ? <b>{money(r.vat)}</b> : money(r.vat)}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </section>
          <section>
            <p className={failed.length ? "bad" : "muted"}>
              {failed.length === 0 ? "✓ Sumele de control se potrivesc." : `${failed.length} sume de control nu se potrivesc:`}
            </p>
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
