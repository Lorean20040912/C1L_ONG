import { useCallback, useEffect, useState } from "react";
import { api, apiDownload } from "../../api/client";
import { monthPeriod } from "../../api/payroll";
import { day } from "../../lib/format";
import { useAction } from "../../lib/useAction";
import { POSTING_ROLES, can, useShell } from "../../shell/tabs";
import { Messages } from "../admin/Messages";

interface Irm19Row {
  no: number;
  full_name: string;
  idnp: string;
  cpas: string | null;
  category: string;
  date_from: string | null;
  date_to: string | null;
  event_code: string | null;
  event_label: string | null;
  reason_code: string | null;
  reason: string | null;
  event_date: string;
}
interface Irm19 {
  year: number;
  month: number;
  rows: Irm19Row[];
  errors: string[];
}

/** IRM19 ca în 1C: angajările (01 / 05) și încetările (02, cu temeiul) din lună, cu data evenimentului. */
export function Irm19Screen() {
  const { orgId, role } = useShell();
  const [period, setPeriod] = useState(monthPeriod());
  const [report, setReport] = useState<Irm19 | null>(null);
  const { busy, error, info, run } = useAction();
  const [year, month] = period.split("-").map(Number);
  const base = `/organizations/${orgId}/reports/irm19/${year}/${month}`;

  const load = useCallback(() => {
    setReport(null);
    run(async () => setReport(await api<Irm19>(base)));
  }, [base, run]);
  useEffect(load, [load]);

  const download = () => run(() => apiDownload(`${base}/xml`, `IRM19_${year}_${String(month).padStart(2, "0")}.xml`));

  return (
    <>
      <h1>IRM19 — informația privind angajările și încetările raporturilor de muncă</h1>
      <div className="bar">
        <label htmlFor="irm-period" className="muted">
          Luna
        </label>
        <input id="irm-period" className="b" type="month" value={period} onChange={(e) => e.target.value && setPeriod(e.target.value)} />
        <button className="b" onClick={load} disabled={busy}>
          Actualizează
        </button>
        <span className="sp" />
        {can(role, POSTING_ROLES) && (
          <button className="b primary" onClick={download} disabled={busy || !report || report.errors.length > 0 || report.rows.length === 0}>
            Export XML (e-Cabinet SFS)
          </button>
        )}
      </div>
      <Messages error={error} info={info} />
      {report && report.errors.length > 0 && (
        <div className="hint warn">
          {report.errors.map((e) => (
            <div key={e}>• {e}</div>
          ))}
        </div>
      )}
      {report && (
        <table className="grid">
          <thead>
            <tr>
              <th>Nr.</th>
              <th>Persoana</th>
              <th>IDNP</th>
              <th>Data cu</th>
              <th>Data po</th>
              <th>Categoria</th>
              <th title="01 — angajare pe perioadă nedeterminată; 05 — pe perioadă determinată; 02 — încetarea raporturilor de muncă">
                Cod modificare raporturi *
              </th>
              <th title="Codul temeiului se ia din cifrele de la începutul câmpului „Motiv” din ordinul de concediere (ex. „114 …”)">
                Motivul concedierii *
              </th>
              <th>Data evenimentului</th>
            </tr>
          </thead>
          <tbody>
            {report.rows.length === 0 && (
              <tr>
                <td colSpan={9} className="muted">
                  În această lună nu sunt angajări sau concedieri.
                </td>
              </tr>
            )}
            {report.rows.map((r) => (
              <tr key={r.no}>
                <td>{r.no}</td>
                <td>{r.full_name}</td>
                <td>{r.idnp}</td>
                <td>{r.date_from ? day(r.date_from) : ""}</td>
                <td>{r.date_to ? day(r.date_to) : ""}</td>
                <td>{r.category}</td>
                <td title={r.event_label ?? ""}>{r.event_code}</td>
                <td title={r.reason ?? ""}>{r.reason_code ?? r.reason ?? ""}</td>
                <td>{day(r.event_date)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </>
  );
}
