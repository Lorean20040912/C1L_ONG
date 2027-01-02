import { useEffect, useState } from "react";
import { api } from "../../api/client";
import type { ControlFigures } from "../../api/ffx";
import { day, money, today } from "../../lib/format";
import { useShell } from "../../shell/tabs";
import { Messages } from "../admin/Messages";

/** Cifre de control: valoarea bilanțieră a fondurilor fixe = sold(123 Dt) − sold(124 Kt) = sold Kt 341 (fondul de imobilizări). */
export function ControlFiguresScreen() {
  const { orgId } = useShell();
  const [asOf, setAsOf] = useState(today());
  const [data, setData] = useState<ControlFigures | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setError(null);
    api<ControlFigures>(`/organizations/${orgId}/ffx/control-figures?as_of=${asOf}`)
      .then(setData)
      .catch((e: Error) => setError(e.message));
  }, [orgId, asOf]);

  return (
    <>
      <h1>Cifre de control</h1>
      <Messages error={error} info={null} />
      <div className="form">
        <label htmlFor="cf-date">La data</label>
        <input id="cf-date" type="date" value={asOf} onChange={(e) => setAsOf(e.target.value)} />
      </div>
      {data && (
        <>
          <div className={data.ok ? "hint" : "error"} role="status">
            {data.ok ? "Toate cifrele de control corespund." : "Există diferențe: verificați rândurile marcate mai jos."} (la {day(data.as_of)})
          </div>
          <table className="grid">
            <thead>
              <tr>
                <th>Verificarea</th>
                <th className="num">Stânga</th>
                <th className="num">Dreapta</th>
                <th className="num">Diferența</th>
                <th>Rezultat</th>
              </tr>
            </thead>
            <tbody>
              {data.checks.map((c) => (
                <tr key={c.code}>
                  <td>
                    {c.label}
                    {c.detail && <div className="muted">{c.detail}</div>}
                  </td>
                  <td className="num">{c.code === "turnovers" ? c.left : money(c.left)}</td>
                  <td className="num">{c.code === "turnovers" ? c.right : money(c.right)}</td>
                  <td className="num">{c.code === "turnovers" ? c.difference : money(c.difference)}</td>
                  <td>{c.ok ? "✓ corect" : "✗ diferență"}</td>
                </tr>
              ))}
            </tbody>
          </table>

          <h2>Pe mijloace fixe (cu fond de imobilizări)</h2>
          <table className="grid">
            <thead>
              <tr>
                <th>Nr. inventar</th>
                <th>Denumirea</th>
                <th className="num">Valoarea</th>
                <th className="num">Amortizarea</th>
                <th className="num">Valoarea de bilanț</th>
                <th className="num">Fondul 341</th>
                <th>Rezultat</th>
              </tr>
            </thead>
            <tbody>
              {data.assets.map((a) => (
                <tr key={a.id}>
                  <td>{a.inventory_no}</td>
                  <td>{a.name}</td>
                  <td className="num">{money(a.initial_cost)}</td>
                  <td className="num">{money(a.accumulated)}</td>
                  <td className="num">{money(a.book_value)}</td>
                  <td className="num">{money(a.fund)}</td>
                  <td>{a.ok ? "✓" : `✗ ${money(a.difference)}`}</td>
                </tr>
              ))}
              {data.assets.length === 0 && (
                <tr>
                  <td colSpan={7} className="muted">
                    Nu sunt mijloace fixe date în exploatare prin act.
                  </td>
                </tr>
              )}
            </tbody>
          </table>

          <h2>Surse pe finanțatori (537 / 425) și valută (243)</h2>
          <table className="grid">
            <thead>
              <tr>
                <th>Finanțator</th>
                <th className="num">Sold sursă, lei</th>
                <th>Valută pe contul 243</th>
              </tr>
            </thead>
            <tbody>
              {data.funders.map((f) => (
                <tr key={f.id}>
                  <td>
                    {f.code} · {f.name}
                  </td>
                  <td className="num">{money(f.source_balance)}</td>
                  <td>
                    {f.currency_holdings.map((h) => (
                      <div key={h.currency}>
                        {money(h.currency_balance)} {h.currency} = {money(h.mdl_balance)} lei
                      </div>
                    ))}
                  </td>
                </tr>
              ))}
              {data.funders.length === 0 && (
                <tr>
                  <td colSpan={3} className="muted">
                    Nu sunt mișcări pe finanțatori.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
          <div className="hint">Pragul mijlocului fix în vigoare: {money(data.threshold)} lei (se modifică în Politica contabilă).</div>
        </>
      )}
    </>
  );
}
