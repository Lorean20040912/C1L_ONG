import { useCallback, useEffect, useState } from "react";
import { api } from "../../api/client";
import { day, money } from "../../lib/format";
import { useAction } from "../../lib/useAction";
import { tabForLink, useShell } from "../../shell/tabs";
import { openDrill, type Drill } from "./drill";

interface Dash {
  as_of: string;
  money: {
    account_id: string;
    code: string;
    name: string;
    currency: string;
    balance: string;
    drill: Drill;
  }[];
  money_total_mdl: string;
  receivables: string;
  payables: string;
  income: string;
  expense: string;
  result: string;
  series: { month: string; income: string; expense: string }[];
  targets: {
    grant: string;
    received: string;
    spent: string;
    balance: string;
    drill: Drill;
  }[];
  upcoming: {
    key: string;
    title: string;
    due_date: string;
    status_label: string;
    link: string | null;
  }[];
  overdue: {
    key: string;
    title: string;
    due_date: string;
    status_label: string;
    link: string | null;
  }[];
}

/** Rapoarte pentru conducător (cap. 11.5): solduri, venituri / cheltuieli, surse țintă, termene. */
export function ManagerDashboard() {
  const shell = useShell();
  const [asOf, setAsOf] = useState(() => new Date().toISOString().slice(0, 10));
  const [d, setD] = useState<Dash | null>(null);
  const { error, run } = useAction();
  const load = useCallback(
    () =>
      run(async () =>
        setD(
          await api<Dash>(
            `/organizations/${shell.orgId}/dashboard?date_to=${asOf}`,
          ),
        ),
      ),
    [shell.orgId, asOf, run],
  );
  useEffect(() => void load(), [load]);

  const max = Math.max(
    1,
    ...(d?.series ?? []).flatMap((s) => [Number(s.income), Number(s.expense)]),
  );
  const open = (link: string | null) => link && shell.openTab(tabForLink(link));

  return (
    <>
      <h1>Panou conducător</h1>
      <div className="bar">
        <input
          className="b"
          type="date"
          aria-label="La data"
          value={asOf}
          onChange={(e) => e.target.value && setAsOf(e.target.value)}
        />
        <button className="b primary" onClick={load}>
          Actualizează
        </button>
      </div>
      {error && <div className="error">{error}</div>}
      {d && (
        <>
          <div className="dash-grid">
            <div className="dash-card">
              <div className="muted">Mijloace bănești (lei)</div>
              <div className="v">{money(d.money_total_mdl)}</div>
            </div>
            <div className="dash-card">
              <div className="muted">Creanțe (221)</div>
              <div className="v">{money(d.receivables)}</div>
            </div>
            <div className="dash-card">
              <div className="muted">Datorii față de furnizori (521)</div>
              <div className="v">{money(d.payables)}</div>
            </div>
            <div className="dash-card">
              <div className="muted">Venituri {d.as_of.slice(0, 4)}</div>
              <div className="v">{money(d.income)}</div>
            </div>
            <div className="dash-card">
              <div className="muted">Cheltuieli {d.as_of.slice(0, 4)}</div>
              <div className="v">{money(d.expense)}</div>
            </div>
            <div className="dash-card">
              <div className="muted">Rezultat</div>
              <div className="v">{money(d.result)}</div>
            </div>
          </div>
          <h2>Solduri în casă și bancă</h2>
          <table className="grid">
            <thead>
              <tr>
                <th>Cont</th>
                <th>Denumire</th>
                <th>Valuta</th>
                <th className="num">Sold</th>
              </tr>
            </thead>
            <tbody>
              {d.money.length === 0 && (
                <tr>
                  <td colSpan={4} className="muted">
                    Fără solduri.
                  </td>
                </tr>
              )}
              {d.money.map((m, i) => (
                <tr key={i} onClick={() => openDrill(shell, m.drill)}>
                  <td>
                    <span className="link">{m.code}</span>
                  </td>
                  <td>{m.name}</td>
                  <td>{m.currency}</td>
                  <td className="num">{money(m.balance)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <h2>Venituri și cheltuieli pe luni</h2>
          <div className="dash-bars">
            {d.series.length === 0 && (
              <span className="muted">Fără mișcări în an.</span>
            )}
            {d.series.map((s) => (
              <div key={s.month} className="dash-bar">
                <span>{s.month.slice(0, 7)}</span>
                <div>
                  <div className="track">
                    <i
                      style={{
                        width: `${(Number(s.income) / max) * 100}%`,
                        background: "#3a8f4e",
                      }}
                    />
                  </div>
                  <div className="track">
                    <i
                      style={{
                        width: `${(Number(s.expense) / max) * 100}%`,
                        background: "#c0562b",
                      }}
                    />
                  </div>
                </div>
                <span className="num">
                  {money(s.income)} / {money(s.expense)}
                </span>
              </div>
            ))}
            <span className="muted">
              Verde — venituri (clasa 6), portocaliu — cheltuieli (clasa 7).
            </span>
          </div>
          {d.targets.length > 0 && (
            <>
              <h2>Surse țintă pe proiect (425 / 537)</h2>
              <table className="grid">
                <thead>
                  <tr>
                    <th>Proiect</th>
                    <th className="num">Încasat (425)</th>
                    <th className="num">Consumat (537 Dt)</th>
                    <th className="num">Rămas pe 537</th>
                  </tr>
                </thead>
                <tbody>
                  {d.targets.map((t, i) => (
                    <tr
                      key={i}
                      onClick={() =>
                        openDrill(shell, t.drill, {
                          osv: "Balanța de verificare (OSV)",
                        })
                      }
                    >
                      <td>
                        <span className="link">{t.grant}</span>
                      </td>
                      <td className="num">{money(t.received)}</td>
                      <td className="num">{money(t.spent)}</td>
                      <td className="num">{money(t.balance)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </>
          )}
          <h2>Termene</h2>
          <table className="grid">
            <tbody>
              {[...d.overdue, ...d.upcoming].length === 0 && (
                <tr>
                  <td className="muted">
                    Nicio obligație apropiată sau restantă.
                  </td>
                </tr>
              )}
              {d.overdue.map((o) => (
                <tr key={o.key} onClick={() => open(o.link)}>
                  <td>{day(o.due_date)}</td>
                  <td>{o.title}</td>
                  <td className="bad">{o.status_label}</td>
                </tr>
              ))}
              {d.upcoming.map((o) => (
                <tr key={o.key} onClick={() => open(o.link)}>
                  <td>{day(o.due_date)}</td>
                  <td>{o.title}</td>
                  <td>{o.status_label}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p>
            <button
              className="link"
              onClick={() =>
                shell.openTab(tabForLink("Sarcinile contabilului"))
              }
            >
              Toate sarcinile contabilului →
            </button>
          </p>
        </>
      )}
    </>
  );
}
