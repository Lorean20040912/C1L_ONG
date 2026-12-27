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

interface LineExec {
  grant_id: string;
  grant_code: string;
  budget_line_id: string;
  code: string;
  name: string;
  planned: string;
  spent: string;
  remaining: string;
  over: string;
  currency: string;
  is_group?: boolean;
  parent_id?: string | null;
  reported?: string;
}

const n = (v: string | number) => Number(v) || 0;
const pct = (a: number, b: number) => (b > 0 ? Math.round((a / b) * 100) : 0);

/** Graficul lunar: venituri și cheltuieli, bare alăturate pe o singură axă, cu valori la trecerea mouse-ului. */
function MonthsChart({ series }: { series: Dash["series"] }) {
  const [hover, setHover] = useState<number | null>(null);
  const rows = series.slice(-12);
  const max = Math.max(1, ...rows.flatMap((s) => [n(s.income), n(s.expense)]));
  const W = 1000;
  const H = 220;
  const pad = { l: 56, r: 8, t: 12, b: 26 };
  const slot = (W - pad.l - pad.r) / Math.max(rows.length, 1);
  const bw = Math.min(22, (slot - 10) / 2);
  const y = (v: number) => pad.t + (H - pad.t - pad.b) * (1 - v / max);
  const [table, setTable] = useState(false);
  const ticks = [max / 2, max];
  return (
    <div className="boss-chart">
      <div className="boss-legend">
        <span>
          <i style={{ background: "#257de0" }} /> Venituri
        </span>
        <span>
          <i style={{ background: "#f47230" }} /> Cheltuieli
        </span>
        <button className="b small link" onClick={() => setTable((v) => !v)}>
          {table ? "Grafic" : "Tabel"}
        </button>
        {hover !== null && rows[hover] && (
          <span className="boss-tip">
            {MONTHS[Number(rows[hover].month.slice(5, 7)) - 1]}{" "}
            {rows[hover].month.slice(0, 4)}: venituri{" "}
            <b>{rounded(rows[hover].income)}</b> · cheltuieli{" "}
            <b>{rounded(rows[hover].expense)}</b> · rezultat{" "}
            <b>
              {rounded(String(n(rows[hover].income) - n(rows[hover].expense)))}
            </b>{" "}
            lei
          </span>
        )}
      </div>
      {table ? (
        <table className="grid">
          <thead>
            <tr>
              <th>Luna</th>
              <th className="num">Venituri</th>
              <th className="num">Cheltuieli</th>
              <th className="num">Rezultat</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((s) => (
              <tr key={s.month}>
                <td>{s.month}</td>
                <td className="num">{money(s.income)}</td>
                <td className="num">{money(s.expense)}</td>
                <td className="num">
                  {money(String(n(s.income) - n(s.expense)))}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <svg
          viewBox={`0 0 ${W} ${H}`}
          role="img"
          aria-label="Venituri și cheltuieli pe luni"
        >
          <line
            x1={pad.l}
            x2={W - pad.r}
            y1={y(0)}
            y2={y(0)}
            stroke="#d0d7de"
          />
          {ticks.map((t) => (
            <g key={t}>
              <line
                x1={pad.l}
                x2={W - pad.r}
                y1={y(t)}
                y2={y(t)}
                stroke="#eaeef2"
              />
              <text
                x={pad.l - 6}
                y={y(t) + 4}
                textAnchor="end"
                fontSize="11"
                fill="#57606a"
              >
                {rounded(String(t))}
              </text>
            </g>
          ))}
          {rows.map((s, i) => {
            const x0 = pad.l + i * slot + (slot - 2 * bw - 2) / 2;
            const inc = n(s.income);
            const exp = n(s.expense);
            return (
              <g
                key={s.month}
                onMouseEnter={() => setHover(i)}
                onMouseLeave={() => setHover(null)}
              >
                <rect
                  x={pad.l + i * slot}
                  y={0}
                  width={slot}
                  height={H}
                  fill={hover === i ? "#f6f8fa" : "transparent"}
                />
                <rect
                  x={x0}
                  y={y(inc)}
                  width={bw}
                  height={Math.max(0, y(0) - y(inc))}
                  rx={3}
                  fill="#257de0"
                />
                <rect
                  x={x0 + bw + 2}
                  y={y(exp)}
                  width={bw}
                  height={Math.max(0, y(0) - y(exp))}
                  rx={3}
                  fill="#f47230"
                />
                <text
                  x={pad.l + i * slot + slot / 2}
                  y={H - 8}
                  textAnchor="middle"
                  fontSize="11"
                  fill="#57606a"
                >
                  {MONTHS[Number(s.month.slice(5, 7)) - 1]}
                </text>
              </g>
            );
          })}
        </svg>
      )}
    </div>
  );
}

/** Execuția proiectelor (ONG): fiecare proiect cu liniile lui de buget — planificat, cheltuit, rest, procent. */
function ProjectsExecution({
  orgId,
  open,
}: {
  orgId: string;
  open: (l: string) => void;
}) {
  const [lines, setLines] = useState<LineExec[] | null>(null);
  const [openG, setOpenG] = useState<string | null>(null);
  useEffect(() => {
    api<LineExec[]>(`/organizations/${orgId}/budget-execution`)
      .then(setLines)
      .catch(() => setLines([]));
  }, [orgId]);
  if (!lines) return null;
  if (lines.length === 0)
    return (
      <p className="muted">
        Nu sunt proiecte cu buget pe linii.{" "}
        <button className="b link" onClick={() => open("Granturi și proiecte")}>
          Adăugați un proiect
        </button>
      </p>
    );
  const grants = new Map<string, LineExec[]>();
  for (const l of lines)
    grants.set(l.grant_id, [...(grants.get(l.grant_id) ?? []), l]);
  return (
    <div className="boss-projects">
      {[...grants.entries()].map(([gid, ls]) => {
        // totalul proiectului: liniile de nivel superior (categoriile cuprind sublinile)
        const leaves = ls.filter((l) => !l.parent_id);
        const plan = leaves.reduce((t, l) => t + n(l.planned), 0);
        const spent = leaves.reduce((t, l) => t + n(l.spent), 0);
        const over = ls.filter((l) => !l.is_group && n(l.over) > 0).length;
        const reported = leaves.reduce((t, l) => t + n(l.reported ?? 0), 0);
        const p = pct(spent, plan);
        const isOpen = openG === gid || grants.size === 1;
        return (
          <div key={gid} className={`boss-proj${over ? " has-over" : ""}`}>
            <button
              className="boss-proj-head"
              onClick={() => setOpenG(isOpen ? null : gid)}
              aria-expanded={isOpen}
            >
              <b>{ls[0].grant_code}</b>
              <span className="bar-track">
                <i
                  className={p > 100 ? "bad" : p >= 90 ? "warn" : "ok"}
                  style={{ width: `${Math.min(100, p)}%` }}
                />
              </span>
              <span className="num">
                {rounded(String(spent))} / {rounded(String(plan))}{" "}
                {ls[0].currency} · <b>{p}%</b>
                {reported > 0 && (
                  <span className="muted">
                    {" "}
                    · raportat finanțatorului {rounded(String(reported))} (
                    {pct(reported, plan)}%)
                  </span>
                )}
              </span>
              {over > 0 && (
                <span className="chip-bad">⚠ {over} linii depășite</span>
              )}
              <span className="muted">{isOpen ? "▾" : "▸"}</span>
            </button>
            {isOpen && (
              <table className="grid boss-lines">
                <thead>
                  <tr>
                    <th>Linia de buget</th>
                    <th className="num">Planificat</th>
                    <th
                      className="num"
                      title="Din documentele înregistrate în contabilitate"
                    >
                      Cheltuit (contabilitate)
                    </th>
                    <th className="num">Rămas</th>
                    <th>Executat</th>
                    <th
                      className="num"
                      title="Din rapoartele de cheltuieli către finanțator — separat, nu se adună cu contabilitatea"
                    >
                      Raportat finanțatorului
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {ls.map((l) => {
                    const lp = pct(n(l.spent), n(l.planned));
                    return (
                      <tr
                        key={l.budget_line_id}
                        className={`${n(l.over) > 0 ? "row-minus" : ""}${l.is_group ? " group-row" : ""}`}
                      >
                        <td>
                          <b>{l.code}</b>{" "}
                          {l.is_group ? <b>{l.name}</b> : l.name}
                        </td>
                        <td className="num">{money(l.planned)}</td>
                        <td className="num">{money(l.spent)}</td>
                        <td className="num">
                          {n(l.over) > 0 ? (
                            <b className="bad">−{money(l.over)}</b>
                          ) : (
                            money(l.remaining)
                          )}
                        </td>
                        <td className="exec">
                          <span className="bar-track">
                            <i
                              className={
                                lp > 100 ? "bad" : lp >= 90 ? "warn" : "ok"
                              }
                              style={{ width: `${Math.min(100, lp)}%` }}
                            />
                          </span>{" "}
                          <span className="num">{lp}%</span>
                          {lp > 100 && (
                            <span className="bad small"> depășit</span>
                          )}
                        </td>
                        <td className="num">
                          {n(l.reported ?? 0) ? money(l.reported ?? "0") : "—"}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            )}
          </div>
        );
      })}
    </div>
  );
}

/** Panoul conducătorului: în câteva secunde — câți bani sunt, rezultatul, cine cui datorează, ce e restant și, la
 *  ONG, cât s-a executat din fiecare linie de buget a fiecărui proiect. */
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
  const cash = n(d.money_total_mdl);
  const due = n(d.salaries) + n(d.taxes);
  const lateSum = d.late_clients.reduce((t, c) => t + n(c.balance), 0);
  const soon = d.upcoming.filter(
    (o) => (new Date(o.due_date).getTime() - Date.now()) / 864e5 <= 14,
  );
  const kpis: {
    label: string;
    value: string;
    note?: string;
    tone?: string;
    link?: string;
  }[] = [
    {
      label: "Bani acum",
      value: d.money_total_mdl,
      note: "bancă și casă",
      tone: cash < 0 ? "bad" : "",
      link: "Bancă și casă",
    },
    {
      label: `${isNgo ? "Rezultat" : "Profit"} ${year}`,
      value: d.result,
      note: `venituri ${rounded(d.income)} − cheltuieli ${rounded(d.expense)}`,
      tone: n(d.result) < 0 ? "bad" : "good",
    },
    {
      label: "Clienții ne datorează",
      value: d.receivables,
      note: lateSum
        ? `din care după termen ${rounded(String(lateSum))}`
        : "nimic după termen",
      tone: lateSum ? "warn" : "",
      link: "Sold clienți",
    },
    {
      label: "Datorăm furnizorilor",
      value: d.payables,
      link: "Datorii față de furnizori",
    },
    {
      label: "Salarii și impozite de plătit",
      value: String(due),
      note:
        due === 0
          ? ""
          : cash >= due
            ? "acoperite de bani"
            : `lipsesc ${rounded(String(due - cash))}`,
      tone: due > cash ? "bad" : "",
    },
  ];

  return (
    <div className="boss2">
      <div className="boss2-head">
        <h1>Pentru conducător</h1>
        <span className="muted">la {day(d.as_of)}</span>
        <span className="grow" />
        <button className="b" onClick={() => load()}>
          ↻ Actualizează
        </button>
      </div>

      {d.overdue.length > 0 ? (
        <div
          className="boss2-alert bad"
          onClick={() =>
            document
              .getElementById("boss-todo")
              ?.scrollIntoView({ behavior: "smooth" })
          }
        >
          ⚠ <b>{d.overdue.length}</b>{" "}
          {d.overdue.length === 1 ? "termen depășit" : "termene depășite"} la
          declarații și plăți — vedeți „De făcut”
        </div>
      ) : (
        <div className="boss2-alert ok">
          ✓ Nimic restant la declarații și plăți
        </div>
      )}

      <div className="boss2-kpis">
        {kpis.map((k) => (
          <div
            key={k.label}
            className={`boss2-kpi ${k.tone ?? ""}${k.link ? " click" : ""}`}
            onClick={() => k.link && open(k.link)}
          >
            <span>{k.label}</span>
            <b>
              {rounded(k.value)} <small>lei</small>
            </b>
            {k.note && <em>{k.note}</em>}
          </div>
        ))}
      </div>

      {isNgo && (
        <section className="boss2-box">
          <h2>Proiectele: execuția pe linii de buget</h2>
          <ProjectsExecution orgId={shell.orgId} open={(l) => open(l)} />
        </section>
      )}

      <div className="boss2-cols">
        <section className="boss2-box" id="boss-todo">
          <h2>De făcut</h2>
          {d.overdue.length + soon.length === 0 ? (
            <p className="muted">Nimic în următoarele 2 săptămâni.</p>
          ) : (
            <ul className="boss2-list">
              {[...d.overdue, ...soon].slice(0, 8).map((o) => {
                const late = d.overdue.includes(o);
                return (
                  <li
                    key={o.key}
                    className={late ? "bad" : ""}
                    onClick={() => open(o.link)}
                  >
                    <span className={`date ${late ? "bad" : ""}`}>
                      {day(o.due_date)}
                    </span>
                    <span>{o.title}</span>
                    {late && <span className="chip-bad">depășit</span>}
                  </li>
                );
              })}
            </ul>
          )}
        </section>
        <section className="boss2-box">
          <h2>Banii pe conturi</h2>
          {d.money.length === 0 ? (
            <p className="muted">Nu sunt conturi cu sold.</p>
          ) : (
            <ul className="boss2-list">
              {d.money.map((m) => (
                <li key={`${m.account_id}-${m.currency}`}>
                  <span className="date">{m.code}</span>
                  <span>{m.name}</span>
                  <b className="num">
                    {money(m.balance)} {m.currency ?? "MDL"}
                  </b>
                </li>
              ))}
            </ul>
          )}
          {d.late_clients.length > 0 && (
            <>
              <h2>Clienții care întârzie plata</h2>
              <ul className="boss2-list">
                {d.late_clients.map((c) => (
                  <li
                    key={c.counterparty_id ?? c.name}
                    className="bad"
                    onClick={() => open("Sold clienți")}
                  >
                    <span className="date bad">{c.days_late} zile</span>
                    <span>
                      {c.name}{" "}
                      <small className="muted">
                        ({c.invoices} {c.invoices === 1 ? "factură" : "facturi"}
                        )
                      </small>
                    </span>
                    <b className="num">{money(c.balance)}</b>
                  </li>
                ))}
              </ul>
            </>
          )}
        </section>
      </div>

      {d.series.length > 0 && (
        <section className="boss2-box">
          <h2>Venituri și cheltuieli pe luni</h2>
          <MonthsChart series={d.series} />
        </section>
      )}
    </div>
  );
}
