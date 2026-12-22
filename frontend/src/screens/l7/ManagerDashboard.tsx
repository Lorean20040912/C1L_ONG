import { useCallback, useEffect, useState } from "react";
import { api } from "../../api/client";
import { day, money } from "../../lib/format";
import { useAction } from "../../lib/useAction";
import { useIsNgo } from "../../lib/useIsNgo";
import { tabForLink, useShell } from "../../shell/tabs";

interface Obligation {
  key: string;
  title: string;
  due_date: string;
  status_label: string;
  link: string | null;
}
interface Dash {
  as_of: string;
  money_total_mdl: string;
  salaries: string;
  money: {
    account_id: string;
    code: string;
    name: string;
    currency: string | null;
    balance: string;
  }[];
  late_clients: {
    counterparty_id: string | null;
    name: string;
    invoices: number;
    balance: string;
    oldest_due: string;
    days_late: number;
  }[];
  receivables: string;
  payables: string;
  taxes: string;
  income: string;
  expense: string;
  result: string;
  series: { month: string; income: string; expense: string }[];
  targets: {
    grant: string;
    received: string;
    spent: string;
    balance: string;
  }[];
  upcoming: Obligation[];
  overdue: Obligation[];
}

const MONTHS = [
  "ian",
  "feb",
  "mar",
  "apr",
  "mai",
  "iun",
  "iul",
  "aug",
  "sep",
  "oct",
  "noi",
  "dec",
];
const rounded = (v: string) =>
  money(String(Math.round(Number(v)))).replace(/,00$/, "");

/** Panoul conducătorului: în câteva secunde — câți bani sunt, profitul, cine cui datorează și ce e restant. */
export function ManagerDashboard() {
  const shell = useShell();
  const isNgo = useIsNgo(shell.orgId);
  const [d, setD] = useState<Dash | null>(null);
  const { error, run } = useAction();
  const load = useCallback(
    () =>
      run(async () =>
        setD(await api<Dash>(`/organizations/${shell.orgId}/dashboard`)),
      ),
    [shell.orgId, run],
  );
  useEffect(() => void load(), [load]);
  const open = (link: string | null) => link && shell.openTab(tabForLink(link));

  if (error) return <div className="error">{error}</div>;
  if (!d) return <h1>Pentru conducător</h1>;

  const year = d.as_of.slice(0, 4);
  const profit = Number(d.result);
  const soon = d.upcoming.filter(
    (o) => (new Date(o.due_date).getTime() - Date.now()) / 864e5 <= 14,
  );
  const todo = [...d.overdue, ...soon].slice(0, 5);
  const last = d.series.slice(-6);
  const max = Math.max(
    1,
    ...last.flatMap((s) => [Number(s.income), Number(s.expense)]),
  );

  return (
    <div className="boss">
      <h1>Pentru conducător</h1>
      <div className={`boss-status ${d.overdue.length ? "bad" : "ok"}`}>
        {d.overdue.length
          ? `⚠ ${d.overdue.length} ${d.overdue.length === 1 ? "termen depășit" : "termene depășite"} — vedeți mai jos`
          : "✓ Nimic restant"}
      </div>

      {(() => {
        const cash = Number(d.money_total_mdl);
        const due = Number(d.salaries) + Number(d.taxes);
        const share = cash > 0 ? Math.round((due / cash) * 100) : null;
        const late = d.late_clients.reduce((n, c) => n + c.invoices, 0);
        const ok = cash >= due && late === 0 && d.overdue.length === 0;
        return (
          <div className={`boss-health ${ok ? "ok" : "bad"}`}>
            <b>{ok ? "✓ Finanțele sunt în ordine" : "⚠ Atenție la bani"}</b>
            <div>
              <span>În bancă și casă azi</span>
              <b>{rounded(d.money_total_mdl)} lei</b>
            </div>
            <div>
              <span>Salarii și impozite de plătit</span>
              <b>
                {rounded(String(due))} lei{" "}
                <em>
                  {due === 0
                    ? ""
                    : cash >= due
                      ? "acoperite"
                      : `lipsesc ${rounded(String(due - cash))} lei`}
                </em>
              </b>
            </div>
            <div>
              <span>Facturi neîncasate după termen</span>
              <b>
                {late}{" "}
                <em>
                  {late === 0
                    ? "fără surprize"
                    : `${rounded(d.late_clients.reduce((v, c) => String(Number(v) + Number(c.balance)), "0"))} lei`}
                </em>
              </b>
            </div>
            {d.overdue.length > 0 && (
              <div>
                <span>Declarații și plăți la buget întârziate</span>
                <b>
                  {d.overdue.length} <em>vedeți „De făcut”</em>
                </b>
              </div>
            )}
            {share !== null && due > 0 && (
              <>
                <div className="track">
                  <i style={{ width: `${Math.min(100, share)}%` }} />
                </div>
                <small>
                  Salariile și impozitele — {share}% din soldul de azi
                </small>
              </>
            )}
          </div>
        );
      })()}

      <div className="boss-grid">
        <div
          className={`boss-card ${Number(d.money_total_mdl) < 0 ? "neg" : ""}`}
        >
          <span>Bani acum (bancă și casă)</span>
          <b>{rounded(d.money_total_mdl)} lei</b>
        </div>
        <div className={`boss-card ${profit < 0 ? "neg" : "pos"}`}>
          <span>
            {isNgo ? "Rezultat" : "Profit"} {year}
          </span>
          <b>{rounded(d.result)} lei</b>
          <small>
            venituri {rounded(d.income)} − cheltuieli {rounded(d.expense)}
          </small>
        </div>
        <div className="boss-card click" onClick={() => open("Sold clienți")}>
          <span>Clienții ne datorează</span>
          <b>{rounded(d.receivables)} lei</b>
        </div>
        <div
          className="boss-card click"
          onClick={() => open("Datorii față de furnizori")}
        >
          <span>Datorăm furnizorilor</span>
          <b>{rounded(d.payables)} lei</b>
        </div>
        <div className="boss-card">
          <span>Impozite de plătit</span>
          <b>{rounded(d.taxes)} lei</b>
        </div>
      </div>

      {d.money.length > 1 && (
        <>
          <h2>Bani pe fiecare cont</h2>
          <ul className="boss-todo">
            {d.money.map((m) => (
              <li key={`${m.account_id}-${m.currency}`}>
                <b>{m.code}</b> {m.name} —{" "}
                <b>
                  {money(m.balance)} {m.currency ?? "MDL"}
                </b>
              </li>
            ))}
          </ul>
        </>
      )}

      {d.late_clients.length > 0 && (
        <>
          <h2>Clienții care întârzie plata</h2>
          <ul className="boss-todo">
            {d.late_clients.map((c) => (
              <li
                key={c.counterparty_id ?? c.name}
                className="bad"
                onClick={() => open("Sold clienți")}
              >
                <b>{c.name}</b> — <b>{money(c.balance)} lei</b>
                <small className="muted">
                  {" "}
                  ({c.invoices} {c.invoices === 1 ? "factură" : "facturi"},
                  termen depășit din {day(c.oldest_due)}, {c.days_late} zile)
                </small>
              </li>
            ))}
          </ul>
        </>
      )}

      <h2>De făcut</h2>
      {todo.length === 0 ? (
        <p className="muted">Nimic în următoarele 2 săptămâni.</p>
      ) : (
        <ul className="boss-todo">
          {todo.map((o) => (
            <li
              key={o.key}
              className={d.overdue.includes(o) ? "bad" : ""}
              onClick={() => open(o.link)}
            >
              <b>{day(o.due_date)}</b> {o.title}
              {d.overdue.includes(o) && <em> — depășit</em>}
            </li>
          ))}
        </ul>
      )}

      {last.length > 0 && (
        <>
          <h2>Venituri și cheltuieli pe luni</h2>
          <div className="dash-bars">
            {last.map((s) => (
              <div key={s.month} className="dash-bar">
                <span>
                  {MONTHS[Number(s.month.slice(5, 7)) - 1]}{" "}
                  {s.month.slice(2, 4)}
                </span>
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
                  {rounded(String(Number(s.income) - Number(s.expense)))}
                </span>
              </div>
            ))}
            <span className="muted">
              verde — venituri, portocaliu — cheltuieli; în dreapta — rezultatul
              lunii
            </span>
          </div>
        </>
      )}

      {d.targets.length > 0 && (
        <>
          <h2>Proiecte: bani rămași</h2>
          <ul className="boss-todo">
            {d.targets.map((t) => (
              <li key={t.grant}>
                <b>{t.grant}</b> — rămas de cheltuit{" "}
                <b>{rounded(t.balance)} lei</b>
                <small className="muted"> (cheltuit {rounded(t.spent)})</small>
              </li>
            ))}
          </ul>
        </>
      )}
    </div>
  );
}
