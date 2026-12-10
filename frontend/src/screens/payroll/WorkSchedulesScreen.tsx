import { useCallback, useEffect, useState } from "react";
import { api, downloadFile } from "../../api/client";
import { monthPeriod, type WorkSchedule } from "../../api/payroll";
import type { OrganizationBrief } from "../../api/types";
import { Checkbox } from "../../components/Checkbox";
import { useAction } from "../../lib/useAction";
import { POSTING_ROLES, can, useShell } from "../../shell/tabs";
import { Messages, ReadOnlyNote } from "../admin/Messages";
import { printSchedule, type ScheduleMonth } from "./payrollPrints";

const WD = ["Luni", "Marți", "Miercuri", "Joi", "Vineri", "Sâmbătă", "Duminică"];
const WD2 = ["Lu", "Ma", "Mi", "Jo", "Vi", "Sâ", "Du"];

interface Form {
  name: string;
  mode: "weekly" | "manual";
  week_hours: string;
  days_per_week: string;
  day_hours: string[];
  consider_holidays: boolean;
  is_active: boolean;
}
const EMPTY: Form = { name: "", mode: "weekly", week_hours: "40", days_per_week: "5", day_hours: ["8", "8", "8", "8", "8", "0", "0"], consider_holidays: true, is_active: true };
const n = (s: string) => Number(s.replace(",", ".")) || 0;
const dec = (v: number | string) => String(Math.round(Number(v) * 100) / 100).replace(".", ",");

/** Graficele de lucru (ca „Графики работы” din 1C): normă pe săptămână repartizată automat sau ore pe fiecare zi a săptămânii. */
export function WorkSchedulesScreen({ org }: { org: OrganizationBrief | undefined }) {
  const { orgId, role } = useShell();
  const [rows, setRows] = useState<WorkSchedule[]>([]);
  const [editId, setEditId] = useState<string | null>(null);
  const [form, setForm] = useState<Form | null>(null);
  const [period, setPeriod] = useState(monthPeriod());
  const [cal, setCal] = useState<ScheduleMonth | null>(null);
  const { busy, error, info, run } = useAction();
  const editable = can(role, POSTING_ROLES);
  const base = `/organizations/${orgId}/work-schedules`;
  const [year, month] = period.split("-").map(Number);

  const load = useCallback(() => {
    api<WorkSchedule[]>(base).then(setRows, () => setRows([]));
  }, [base]);
  useEffect(load, [load]);
  useEffect(() => {
    if (!editId) return setCal(null);
    api<ScheduleMonth>(`${base}/${editId}/month/${year}/${month}`).then(setCal, () => setCal(null));
  }, [base, editId, year, month, rows]);

  const edit = (s: WorkSchedule | null) => {
    setEditId(s?.id ?? null);
    setForm(
      s
        ? {
            name: s.name,
            mode: s.mode,
            week_hours: s.week_hours,
            days_per_week: String(s.days_per_week),
            day_hours: s.day_hours.length === 7 ? s.day_hours : s.week.map((d) => d.hours),
            consider_holidays: s.consider_holidays,
            is_active: s.is_active,
          }
        : EMPTY,
    );
  };

  // previzualizarea săptămânii, ca în formular
  const week = form
    ? form.mode === "manual"
      ? form.day_hours.map(n)
      : WD.map((_, i) => (i < n(form.days_per_week) ? n(form.week_hours) / Math.max(1, n(form.days_per_week)) : 0))
    : [];

  const save = () =>
    run(async () => {
      if (!form) return;
      if (!form.name.trim()) throw new Error("Indicați denumirea graficului");
      const body = {
        name: form.name.trim(),
        mode: form.mode,
        week_hours: n(form.week_hours),
        days_per_week: n(form.days_per_week),
        day_hours: form.day_hours.map(n),
        consider_holidays: form.consider_holidays,
        is_active: form.is_active,
      };
      const s = await api<WorkSchedule>(editId ? `${base}/${editId}` : base, { method: editId ? "PUT" : "POST", body });
      setEditId(s.id);
      load();
      return "Graficul a fost salvat.";
    });

  return (
    <>
      <h1>Grafice de lucru</h1>
      <ReadOnlyNote show={!editable} what="graficele le introduce contabilul" />
      <Messages error={error} info={info} />
      <div className="bar">
        {editable && (
          <button className="b primary" onClick={() => edit(null)}>
            Creare
          </button>
        )}
      </div>
      <table className="grid">
        <thead>
          <tr>
            <th>Denumirea</th>
            <th>Mod</th>
            {WD2.map((d) => (
              <th key={d} className="num">
                {d}
              </th>
            ))}
            <th className="num">Ore/săpt.</th>
            <th>Sărbători</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((s) => (
            <tr key={s.id} className={`${editId === s.id ? "sel" : ""} ${s.is_active ? "" : "muted"}`} onClick={() => edit(s)}>
              <td>{s.name}</td>
              <td>{s.mode === "weekly" ? `${dec(s.week_hours)} ore / ${s.days_per_week} zile` : "ore pe fiecare zi"}</td>
              {s.week.map((d, i) => (
                <td key={i} className={`num ${i >= 5 ? "rest" : ""}`}>
                  {Number(d.hours) ? dec(d.hours) : ""}
                </td>
              ))}
              <td className="num">{dec(s.week_total)}</td>
              <td>{s.consider_holidays ? "libere" : "lucrătoare"}</td>
            </tr>
          ))}
          {rows.length === 0 && (
            <tr>
              <td colSpan={11} className="muted">
                Niciun grafic. Fără grafic, contractul lucrează 5 zile × 8 ore × norma din contract (de ex. 0,6 normă = 4,8 ore pe zi).
              </td>
            </tr>
          )}
        </tbody>
      </table>

      {form && (
        <section>
          <h2>{editId ? `Graficul „${form.name}”` : "Grafic nou"}</h2>
          <div className="form">
            <label htmlFor="ws-name">Denumirea</label>
            <input id="ws-name" disabled={!editable} value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} placeholder="ex. 0,6 normă (24 ore pe săptămână)" />
            <label htmlFor="ws-mode">Cum se stabilesc orele</label>
            <select id="ws-mode" disabled={!editable} value={form.mode} onChange={(e) => setForm({ ...form, mode: e.target.value as Form["mode"] })}>
              <option value="weekly">Norma pe săptămână — programul o repartizează pe zile</option>
              <option value="manual">Manual — orele pentru fiecare zi a săptămânii</option>
            </select>
            {form.mode === "weekly" ? (
              <>
                <label htmlFor="ws-week">Ore pe săptămână</label>
                <input id="ws-week" disabled={!editable} value={form.week_hours} onChange={(e) => setForm({ ...form, week_hours: e.target.value })} />
                <label htmlFor="ws-days">Zile de lucru pe săptămână</label>
                <input id="ws-days" disabled={!editable} value={form.days_per_week} onChange={(e) => setForm({ ...form, days_per_week: e.target.value })} />
                <p className="muted full">Orele se împart egal pe primele zile ale săptămânii (de la luni). Ex.: 24 ore / 5 zile = 4,8 ore pe zi, luni–vineri.</p>
              </>
            ) : (
              <>
                {WD.map((d, i) => (
                  <span key={d} style={{ display: "contents" }}>
                    <label htmlFor={`ws-d${i}`}>{d}</label>
                    <input
                      id={`ws-d${i}`}
                      disabled={!editable}
                      value={form.day_hours[i]}
                      onChange={(e) => setForm({ ...form, day_hours: form.day_hours.map((h, j) => (j === i ? e.target.value : h)) })}
                    />
                  </span>
                ))}
                <p className="muted full">0 = zi liberă. Ex.: luni, miercuri, vineri câte 8 ore.</p>
              </>
            )}
            <span />
            <Checkbox disabled={!editable} checked={form.consider_holidays} onChange={(e) => setForm({ ...form, consider_holidays: e.target.checked })} label="Sărbătorile legale sunt zile libere (Sn)" />
            <span />
            <Checkbox disabled={!editable} checked={form.is_active} onChange={(e) => setForm({ ...form, is_active: e.target.checked })} label="Activ (se poate alege la angajare)" />
          </div>
          <p>
            Săptămâna:{" "}
            {week.map((h, i) => (
              <span key={i} className={i >= 5 ? "muted" : ""}>
                {WD2[i]} {dec(h)}
                {i < 6 ? " · " : ""}
              </span>
            ))}{" "}
            = <b>{dec(week.reduce((a, b) => a + b, 0))}</b> ore
          </p>
          <div className="bar">
            {editable && (
              <button className="b primary" disabled={busy} onClick={save}>
                Salvează
              </button>
            )}
            <button className="b" onClick={() => setForm(null)}>
              Închide
            </button>
            <span className="sp" />
            {editId && (
              <>
                <label className="muted" htmlFor="ws-period">
                  Calendarul pe luna
                </label>
                <input id="ws-period" className="b" type="month" value={period} onChange={(e) => e.target.value && setPeriod(e.target.value)} />
                <button className="b" disabled={!cal} onClick={() => cal && printSchedule(cal, org?.name ?? "")}>
                  Tipar
                </button>
                <button className="b" disabled={!cal} title="Graficul lunii în Word (.docx)" onClick={() => run(() => downloadFile(`/organizations/${orgId}/print/docx/schedule/${editId}/${year}/${month}`, "grafic-de-lucru.docx"))}>
                  Word
                </button>
              </>
            )}
          </div>
          {cal && (
            <div className="table-scroll">
              <table className="grid timesheet">
                <thead>
                  <tr>
                    {cal.days.map((d) => (
                      <th key={d.day} className={d.weekday >= 5 || d.holiday ? "rest" : ""}>
                        {d.day}
                        <div className="muted small">{WD2[d.weekday]}</div>
                      </th>
                    ))}
                    <th>Zile</th>
                    <th>Ore</th>
                  </tr>
                </thead>
                <tbody>
                  <tr>
                    {cal.days.map((d) => (
                      <td key={d.day} className={`num ${d.weekday >= 5 || d.holiday ? "rest" : ""}`}>
                        {Number(d.hours) ? dec(d.hours) : d.holiday ? "Sn" : ""}
                      </td>
                    ))}
                    <td className="num">
                      <b>{cal.work_days}</b>
                    </td>
                    <td className="num">
                      <b>{dec(cal.work_hours)}</b>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}
    </>
  );
}
