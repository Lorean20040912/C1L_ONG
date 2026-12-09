import { useCallback, useEffect, useState } from "react";
import { api } from "../../api/client";
import { monthPeriod } from "../../api/payroll";
import type { OrganizationBrief } from "../../api/types";
import { useAction } from "../../lib/useAction";
import { POSTING_ROLES, can, useShell } from "../../shell/tabs";
import { Messages } from "../admin/Messages";
import { printTimesheet, type Timesheet, type TsCell } from "./payrollPrints";

// litere latine pentru tastare rapidă (ca să nu schimbați tastatura pe rusă): P/Я, B/В, M/Б, C/ОТ...
const ALIASES: Record<string, string> = { P: "Я", Y: "Я", B: "В", V: "В", M: "Б", C: "ОТ", OT: "ОТ", D: "К", K: "К", N: "НН", NN: "НН", F: "ДО", DO: "ДО", R: "Р" };

function parseCell(text: string, codes: string[], hoursPerDay: string): TsCell | null {
  const t = text.trim().toUpperCase().replace(",", ".");
  if (!t) return { c: "", h: null };
  const m = t.match(/^([^\d\s.]+)\s*([\d.]+)?$/) ?? t.match(/^()([\d.]+)$/);
  if (!m) return null;
  const raw = m[1] || "Я";
  const code = codes.includes(raw) ? raw : ALIASES[raw];
  if (!code) return null;
  const work = code === "Я" || code === "К";
  const h = m[2] ? m[2] : work ? hoursPerDay : null;
  if (h !== null && (Number.isNaN(Number(h)) || Number(h) > 24)) return null;
  return { c: code, h };
}

const show = (x: TsCell) => (x.c ? `${x.c}${x.h ? " " + String(Number(x.h)).replace(".", ",") : ""}` : "");

/** Pontajul lunii, ca „Табель учета рабочего времени” din 1C: Completează → corectați → Validează → Creare pe baza: calculul salariului. */
export function TimesheetScreen({ org, initialPeriod }: { org: OrganizationBrief | undefined; initialPeriod?: string }) {
  const { orgId, role, openTab } = useShell();
  const [period, setPeriod] = useState(initialPeriod ?? monthPeriod());
  const [ts, setTs] = useState<Timesheet | null>(null);
  const [edit, setEdit] = useState<{ row: number; day: number; text: string } | null>(null);
  const [dirty, setDirty] = useState(false);
  const { busy, error, info, run } = useAction();
  const [year, month] = period.split("-").map(Number);
  const url = `/organizations/${orgId}/timesheets/${year}/${month}`;
  const validated = ts?.status === "validated";
  const editable = can(role, POSTING_ROLES) && !validated;

  const load = useCallback(
    (fresh = false) => {
      api<Timesheet>(`${url}${fresh ? "?fresh=true" : ""}`).then((t) => {
        setTs(t);
        setDirty(fresh);
      }, () => setTs(null));
    },
    [url],
  );
  useEffect(() => load(), [load]);

  const body = () =>
    ts && {
      doc_number: ts.doc_number,
      doc_date: ts.doc_date,
      rows: ts.rows.map((r) => ({ contract_id: r.contract_id, hours_per_day: r.hours_per_day, cells: r.cells })),
    };
  const save = () =>
    run(async () => {
      setTs(await api<Timesheet>(url, { method: "PUT", body: body() }));
      setDirty(false);
      return "Pontajul a fost salvat.";
    });
  const validate = () =>
    run(async () => {
      setTs(await api<Timesheet>(`${url}/validate`, { method: "POST", body: body() }));
      setDirty(false);
      return "Pontajul este validat: zilele lucrate au trecut în calculul salariului.";
    });
  const unvalidate = () =>
    run(async () => {
      setTs(await api<Timesheet>(`${url}/unvalidate`, { method: "POST" }));
      return "Validarea a fost revocată.";
    });
  const toPayroll = () => openTab({ id: `payroll:${period}`, title: `Calcul salariu ${String(month).padStart(2, "0")}.${year}`, kind: "payroll", params: { period } });

  const setCell = (ri: number, day: number, cell: TsCell) => {
    if (!ts) return;
    const rows = ts.rows.map((r, i) => {
      if (i !== ri) return r;
      const cells = r.cells.map((x, j) => (j === day - 1 ? cell : x));
      const by: Record<string, number> = {};
      let hours = 0;
      for (const x of cells) {
        if (x.c) by[x.c] = (by[x.c] ?? 0) + 1;
        if ((x.c === "Я" || x.c === "К") && x.h) hours += Number(x.h);
      }
      return { ...r, cells, totals: { by_code: by, worked_days: (by["Я"] ?? 0) + (by["К"] ?? 0), worked_hours: String(Math.round(hours * 100) / 100) } };
    });
    setTs({ ...ts, rows });
    setDirty(true);
  };
  const commit = () => {
    if (!edit || !ts) return setEdit(null);
    const r = ts.rows[edit.row];
    const cell = parseCell(edit.text, ts.codes.map((c) => c.code), r.hours_per_day);
    if (cell) setCell(edit.row, edit.day, cell);
    else window.alert(`„${edit.text}” nu e un cod de pontaj. Exemple: Я 8, В, Б, ОТ (sau latin: P 8, B, M, C).`);
    setEdit(null);
  };
  const setHours = (ri: number, h: string) => {
    if (!ts) return;
    const v = h.replace(",", ".");
    setTs({
      ...ts,
      rows: ts.rows.map((r, i) =>
        i !== ri ? r : { ...r, hours_per_day: v, cells: r.cells.map((x) => (x.c === "Я" && Number(v) > 0 ? { ...x, h: v } : x)) },
      ),
    });
    setDirty(true);
  };

  const half = ts ? Math.ceil(ts.days.length / 2) : 16;
  const halves = ts ? [ts.days.slice(0, half), ts.days.slice(half)] : [];

  return (
    <>
      <h1>
        Pontaj (tabel de evidență a timpului de lucru) {ts?.exists ? (validated ? "— validat" : "— salvat") : "— nou"}
        {dirty && " *"}
      </h1>
      <div className="bar">
        {can(role, POSTING_ROLES) && !validated && (
          <>
            <button className="b primary" disabled={busy || !ts} onClick={validate}>
              Validează
            </button>
            <button className="b" disabled={busy || !ts} onClick={save}>
              Salvează
            </button>
          </>
        )}
        {can(role, POSTING_ROLES) && validated && (
          <button className="b" disabled={busy} onClick={unvalidate}>
            Revocă validarea
          </button>
        )}
        <button className="b" disabled={!ts?.exists} onClick={toPayroll} title="Deschide calculul salariului pentru luna pontajului">
          Creare pe baza → Calculul salariului
        </button>
        <button className="b" disabled={!ts} onClick={() => ts && printTimesheet(ts, org?.name ?? "", org?.idno ?? "")}>
          Tipărește pontajul
        </button>
        <span className="sp" />
        <label htmlFor="ts-period" className="muted">
          Luna
        </label>
        <input id="ts-period" className="b" type="month" value={period} onChange={(e) => e.target.value && setPeriod(e.target.value)} />
      </div>
      <Messages error={error} info={info} />
      {ts && (
        <>
          <div className="bar">
            <label className="muted" htmlFor="ts-nr">
              Număr
            </label>
            <input id="ts-nr" className="b" size={6} disabled={!editable} value={ts.doc_number ?? ""} onChange={(e) => (setTs({ ...ts, doc_number: e.target.value }), setDirty(true))} />
            <label className="muted" htmlFor="ts-date">
              Data
            </label>
            <input id="ts-date" className="b" type="date" disabled={!editable} value={ts.doc_date} onChange={(e) => (setTs({ ...ts, doc_date: e.target.value }), setDirty(true))} />
            {editable && (
              <button className="b" onClick={() => (!dirty || window.confirm("Grila se reface din calendar; modificările nesalvate se pierd. Continuați?")) && load(true)}>
                Completează
              </button>
            )}
          </div>
          {ts.rows.length === 0 ? (
            <div className="hint">Nu sunt contracte individuale de muncă active în luna aleasă (pontajul se ține doar pentru CIM).</div>
          ) : (
            <div className="table-scroll">
              <table className="grid timesheet">
                <thead>
                  {halves.map((part, hi) => (
                    <tr key={hi}>
                      {hi === 0 && (
                        <>
                          <th rowSpan={2}>Nr</th>
                          <th rowSpan={2}>Angajat</th>
                          <th rowSpan={2} title="Ore pe zi (8 = normă întreagă; 4,8 = 0,6 normă)">
                            Ore/zi
                          </th>
                          <th rowSpan={2}>Total</th>
                        </>
                      )}
                      {part.map((d) => (
                        <th key={d.day} className={d.rest ? "rest" : ""} title={d.holiday ?? undefined}>
                          {d.day} <span className="muted">{d.weekday}</span>
                        </th>
                      ))}
                      {part.length < half && <th />}
                    </tr>
                  ))}
                </thead>
                {ts.rows.map((r, ri) => (
                  <tbody key={r.contract_id} className="tsperson">
                    {halves.map((part, hi) => (
                      <tr key={hi}>
                        {hi === 0 && (
                          <>
                            <td rowSpan={2}>{ri + 1}</td>
                            <td rowSpan={2} className="nowrap">
                              {r.person_name}
                              {r.contract_number && <div className="muted small">{r.contract_number}</div>}
                            </td>
                            <td rowSpan={2}>
                              <input aria-label={`Ore pe zi ${r.person_name}`} size={3} className="num" disabled={!editable} value={String(r.hours_per_day).replace(".", ",")} onChange={(e) => setHours(ri, e.target.value)} />
                            </td>
                            <td rowSpan={2} className="small nowrap">
                              {Object.entries(r.totals.by_code).map(([k, v]) => (
                                <div key={k}>
                                  {k} {v} z.
                                </div>
                              ))}
                              {Number(r.totals.worked_hours) > 0 && <div>{String(r.totals.worked_hours).replace(".", ",")} ore</div>}
                            </td>
                          </>
                        )}
                      {part.map((d) => {
                          const cell = r.cells[d.day - 1];
                          const editing = edit?.row === ri && edit.day === d.day;
                          return (
                            <td
                              key={d.day}
                              className={`tscell ${d.rest ? "rest" : ""} ${cell.c && cell.c !== "Я" && cell.c !== "В" ? "absent" : ""}`}
                              onDoubleClick={() => editable && setEdit({ row: ri, day: d.day, text: show(cell) })}
                              onKeyDown={(e) => {
                                if (!editable || editing) return;
                                if (e.key === "Enter" || e.key === "F2") setEdit({ row: ri, day: d.day, text: show(cell) });
                                else if (e.key.length === 1 && !e.ctrlKey && !e.altKey) {
                                  e.preventDefault(); // altfel litera intră încă o dată în câmpul deschis
                                  setEdit({ row: ri, day: d.day, text: e.key });
                                }
                                else if (e.key === "Delete" || e.key === "Backspace") {
                                  e.preventDefault();
                                  setCell(ri, d.day, { c: "", h: null });
                                }
                              }}
                              tabIndex={0}
                            >
                              {editing ? (
                                <input
                                  autoFocus
                                  size={4}
                                  value={edit.text}
                                  onChange={(e) => setEdit({ ...edit, text: e.target.value })}
                                  onBlur={commit}
                                  onKeyDown={(e) => {
                                    e.stopPropagation();
                                    if (e.key === "Enter") commit();
                                    if (e.key === "Escape") setEdit(null);
                                  }}
                                />
                              ) : (
                                show(cell)
                              )}
                            </td>
                          );
                        })}
                        {part.length < half && <td />}
                      </tr>
                    ))}
                  </tbody>
                ))}
              </table>
            </div>
          )}
          <div className="hint">
            Dublu clic (sau scrieți direct) pe o zi: <b>Я 8</b> prezență cu ore, <b>В</b> odihnă, <b>Б</b> boală, <b>ОТ</b> concediu, <b>К</b> deplasare, <b>НН</b> absență,{" "}
            <b>ДО</b> neplătit, <b>Р</b> maternitate. Se poate tasta și cu litere latine: P 8, B, M, C, D, N, F, R. Del golește ziua. La „Validează” zilele <b>Я</b> și <b>К</b>{" "}
            trec în calculul salariului; apoi „Creare pe baza → Calculul salariului”.
          </div>
        </>
      )}
    </>
  );
}
