import { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "../../api/client";
import { day } from "../../lib/format";
import { useAction } from "../../lib/useAction";
import { POSTING_ROLES, can, tabForLink, useShell } from "../../shell/tabs";

interface Item {
  key: string;
  code: string;
  title: string;
  kind: string;
  period_from: string;
  period_to: string;
  due_date: string;
  status: "done" | "overdue" | "due_soon" | "upcoming";
  status_label: string;
  days_left: number;
  link: string | null;
  note: string | null;
}

const pad = (n: number) => String(n).padStart(2, "0");
const iso = (y: number, m: number, d: number) => `${y}-${pad(m)}-${pad(d)}`;

/** Sarcinile contabilului (cap. 11.4): termene fiscale cu stare, vizualizare listă și calendar lunar. */
export function ObligationsScreen() {
  const { orgId, role, openTab } = useShell();
  const now = new Date();
  const [year, setYear] = useState(now.getFullYear());
  const [month, setMonth] = useState(now.getMonth() + 1);
  const [view, setView] = useState<"list" | "calendar">("list");
  const [hideDone, setHideDone] = useState(false);
  const [items, setItems] = useState<Item[]>([]);
  const { error, info, run } = useAction();
  const base = `/organizations/${orgId}/accountant`;

  const last = new Date(year, month, 0).getDate();
  const range = view === "calendar" ? [iso(year, month, 1), iso(year, month, last)] : [iso(year, 1, 1), iso(year, 12, 31)];
  const load = useCallback(() => run(async () => setItems(await api<Item[]>(`${base}/obligations?date_from=${range[0]}&date_to=${range[1]}`))), [base, range[0], range[1], run]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => void load(), [load]);

  const mark = (it: Item, done: boolean) =>
    run(async () => {
      await api(`${base}/obligations/mark`, { method: "POST", body: { code: it.code, period_from: it.period_from, done } });
      await load();
    });
  const open = (it: Item) => {
    if (it.code === "TVA12") {
      const period = it.period_from.slice(0, 7); // luna declarației, din calendar
      return openTab({ id: `tva12:${period}`, title: `TVA12 ${period.slice(5)}.${period.slice(0, 4)}`, kind: "tva12", params: { period } });
    }
    return it.link && openTab(tabForLink(it.link));
  };
  const shown = items.filter((i) => !(hideDone && i.status === "done"));
  const canMark = can(role, [...POSTING_ROLES]);

  const counts = useMemo(() => ({ overdue: items.filter((i) => i.status === "overdue").length, soon: items.filter((i) => i.status === "due_soon").length, done: items.filter((i) => i.status === "done").length }), [items]);

  const cells = useMemo(() => {
    const first = (new Date(year, month - 1, 1).getDay() + 6) % 7;
    const out: { date: string | null; n: number }[] = Array.from({ length: first }, () => ({ date: null, n: 0 }));
    for (let d = 1; d <= last; d++) out.push({ date: iso(year, month, d), n: d });
    return out;
  }, [year, month, last]);

  return (
    <>
      <h1>Sarcinile contabilului</h1>
      <p className="muted">Termene de raportare și plată (IPC21, TVA, 5-CON, ONG17, RSF2) și sarcinile proprii. Marcați „făcut” după depunere.</p>
      <div className="bar">
        <button className={`b${view === "list" ? " primary" : ""}`} onClick={() => setView("list")}>Listă</button>
        <button className={`b${view === "calendar" ? " primary" : ""}`} onClick={() => setView("calendar")}>Calendar</button>
        <input className="b" type="number" aria-label="Anul" value={year} min={2020} max={2100} style={{ width: 90 }} onChange={(e) => setYear(Number(e.target.value) || year)} />
        {view === "calendar" && (
          <select className="b" aria-label="Luna" value={month} onChange={(e) => setMonth(Number(e.target.value))}>
            {["ianuarie", "februarie", "martie", "aprilie", "mai", "iunie", "iulie", "august", "septembrie", "octombrie", "noiembrie", "decembrie"].map((n, i) => <option key={n} value={i + 1}>{n}</option>)}
          </select>
        )}
        <label className="check"><input type="checkbox" checked={hideDone} onChange={(e) => setHideDone(e.target.checked)} /><span>Ascunde îndeplinitele</span></label>
        <span className="sp" />
        <span className="muted">Restante: <b>{counts.overdue}</b> · în curând: <b>{counts.soon}</b> · îndeplinite: <b>{counts.done}</b></span>
      </div>
      {error && <div className="error">{error}</div>}
      {info && <div className="hint" role="status">{info}</div>}
      {view === "list" ? (
        <table className="grid">
          <thead><tr><th>Termen</th><th>Obligația</th><th>Perioada</th><th>Stare</th><th /></tr></thead>
          <tbody>
            {shown.length === 0 && <tr><td colSpan={5} className="muted">Nicio obligație în fereastra aleasă.</td></tr>}
            {shown.map((it) => (
              <tr key={it.key}>
                <td>{day(it.due_date)}{it.status !== "done" && <span className="muted"> ({it.days_left < 0 ? `${-it.days_left} zile restanță` : it.days_left === 0 ? "azi" : `peste ${it.days_left} zile`})</span>}</td>
                <td>{it.link ? <button className="link" onClick={() => open(it)}>{it.title}</button> : it.title}</td>
                <td>{it.kind === "task" ? "—" : `${day(it.period_from)} – ${day(it.period_to)}`}</td>
                <td className={it.status === "overdue" ? "bad" : ""}>{it.status_label}</td>
                <td>{it.kind !== "task" && canMark && (it.status === "done" ? <button className="b" onClick={() => mark(it, false)}>Redeschide</button> : <button className="b" onClick={() => mark(it, true)}>Marchează făcut</button>)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <>
          <div className="cal-grid">
            {["Lu", "Ma", "Mi", "Jo", "Vi", "Sâ", "Du"].map((d) => <b key={d}>{d}</b>)}
            {cells.map((c, i) => (
              <div key={i} className={`cal-cell${c.date ? "" : " out"}`}>
                {c.n || ""}
                {c.date && shown.filter((it) => it.due_date === c.date).map((it) => (
                  <button key={it.key} className={`link it ${it.status}`} title={`${it.title} — ${it.status_label}`} onClick={() => open(it)}>{it.code}</button>
                ))}
              </div>
            ))}
          </div>
        </>
      )}
    </>
  );
}
