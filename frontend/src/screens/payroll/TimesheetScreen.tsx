import { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "../../api/client";
import { monthPeriod } from "../../api/payroll";
import type { OrganizationBrief } from "../../api/types";
import { useCatalogs } from "../../catalog/useCatalogs";
import { useAction } from "../../lib/useAction";
import { POSTING_ROLES, can, useShell } from "../../shell/tabs";
import { useIsNgo } from "../../lib/useIsNgo";
import { Messages } from "../admin/Messages";
import { DocActions } from "../../components/DocActions";
import {
  byPerson,
  dayTotals,
  printTimesheet,
  printTimesheetFmt,
  type Timesheet,
  type TsCell,
  type TsRow,
} from "./payrollPrints";

interface TsListItem {
  id: string;
  doc_number: string | null;
  doc_date: string | null;
  period_kind: string;
  period_label: string;
  period_from: string;
  period_to: string;
  grant_code: string | null;
  status: string;
  contracts: number;
  hours: string;
}

const PERIODS: [string, string][] = [
  ["month", "Luna curentă"],
  ["first_half", "Prima jumătate a lunii"],
  ["second_half", "A doua jumătate a lunii"],
  ["custom", "Perioadă arbitrară"],
];
const WORKED = new Set(["D", "Dt"]);
const r2 = (v: number) => Math.round(v * 100) / 100;
const dmy = (s: string | null) => (s ? s.split("-").reverse().join(".") : "");
const dec = (v: number | string) => String(r2(Number(v))).replace(".", ",");

/** Text tastat în celulă → {c, h}: un număr = ore lucrate (4,8); altfel codul zilei (C, Cm, Sn...), fără deosebire de majuscule. */
function parseCell(text: string, codes: string[]): TsCell | null {
  const t = text.trim().replace(",", ".");
  if (!t) return { c: "", h: null };
  if (/^\d+(\.\d+)?$/.test(t)) {
    const h = Number(t);
    return h > 24
      ? null
      : h === 0
        ? { c: "", h: null }
        : { c: "", h: String(r2(h)) };
  }
  const low = t.toLowerCase();
  const code =
    codes.find((c) => c.toLowerCase() === low) ??
    codes.find((c) => c.toLowerCase() === low.replace("s", "ș"));
  return code ? { c: code, h: null } : null;
}

function totalsOf(cells: TsCell[]): TsRow["totals"] {
  const by: Record<string, number> = {};
  let hours = 0;
  let days = 0;
  for (const x of cells) {
    if (x.c) by[x.c] = (by[x.c] ?? 0) + 1;
    const h = Number(x.h ?? 0);
    hours += h;
    if (h > 0 || WORKED.has(x.c)) days += 1;
  }
  return { by_code: by, worked_days: days, worked_hours: String(r2(hours)) };
}

/** Tabelele de pontaj ale lunii (ca „Табель” din 1C): jurnalul + documentul (lună / jumătate / perioadă, pe proiect). */
export function TimesheetScreen({
  org,
  initialPeriod,
}: {
  org: OrganizationBrief | undefined;
  initialPeriod?: string;
}) {
  const { orgId, role, openTab } = useShell();
  const ngo = useIsNgo(orgId);
  const { catalogs } = useCatalogs(orgId);
  const hasGrants = catalogs.grants.length > 0;
  const [period, setPeriod] = useState(initialPeriod ?? monthPeriod());
  const [list, setList] = useState<TsListItem[]>([]);
  const [ts, setTs] = useState<Timesheet | null>(null);
  const [edit, setEdit] = useState<{
    row: number;
    day: number;
    text: string;
  } | null>(null);
  const [dirty, setDirty] = useState(false);
  const { busy, error, info, run } = useAction();
  const [year, month] = period.split("-").map(Number);
  const base = `/organizations/${orgId}/timesheets`;
  const validated = ts?.status === "validated";
  const editable = can(role, POSTING_ROLES) && !validated;
  const mm = `${String(month).padStart(2, "0")}.${year}`;

  const loadList = useCallback(() => {
    api<TsListItem[]>(`${base}?year=${year}&month=${month}`).then(setList, () =>
      setList([]),
    );
  }, [base, year, month]);
  useEffect(() => {
    loadList();
    setTs(null);
  }, [loadList]);

  const guard = () =>
    !dirty || window.confirm("Modificările nesalvate se pierd. Continuați?");
  const open = (id: string) => {
    if (ts?.id === id || !guard()) return;
    run(async () => {
      setTs(await api<Timesheet>(`${base}/${id}`));
      setDirty(false);
      return;
    });
  };
  const query = (t: {
    period_kind: string;
    period_from?: string;
    period_to?: string;
    grant_id?: string | null;
  }) => {
    const q = new URLSearchParams({
      year: String(year),
      month: String(month),
      period_kind: t.period_kind,
    });
    if (t.period_kind === "custom" && t.period_from && t.period_to) {
      q.set("period_from", t.period_from);
      q.set("period_to", t.period_to);
    }
    if (t.grant_id) q.set("grant_id", t.grant_id);
    return q.toString();
  };
  const create = () => {
    if (!guard()) return;
    run(async () => {
      setTs(
        await api<Timesheet>(`${base}/new?${query({ period_kind: "month" })}`),
      );
      setDirty(true);
      return;
    });
  };
  /** „Completează”: grila refăcută din graficele angajaților pentru perioada și proiectul din antet. */
  const fill = (head: Timesheet) =>
    run(async () => {
      const fresh = await api<Timesheet>(`${base}/new?${query(head)}`);
      setTs({
        ...fresh,
        id: head.id,
        exists: head.exists,
        status: head.status,
        doc_number: head.doc_number,
        doc_date: head.doc_date,
        approver_name: head.approver_name,
        approver_position: head.approver_position,
        comment: head.comment,
      });
      setDirty(true);
      return;
    });

  const body = (t: Timesheet) => ({
    year: t.year,
    month: t.month,
    period_kind: t.period_kind,
    period_from: t.period_from,
    period_to: t.period_to,
    grant_id: t.grant_id,
    doc_number: t.doc_number,
    doc_date: t.doc_date,
    approver_name: t.approver_name,
    approver_position: t.approver_position,
    comment: t.comment,
    rows: t.rows.map((r) => ({
      contract_id: r.contract_id,
      grant_id: r.grant_id,
      budget_line_id: r.budget_line_id,
      share: r.share,
      description: r.description,
      cells: r.cells,
    })),
  });
  const save = () =>
    run(async () => {
      const t = ts!;
      const saved = t.id
        ? await api<Timesheet>(`${base}/${t.id}`, {
            method: "PUT",
            body: body(t),
          })
        : await api<Timesheet>(base, { method: "POST", body: body(t) });
      setTs(saved);
      setDirty(false);
      loadList();
      return `Pontajul nr. ${saved.doc_number} a fost salvat.`;
    });
  const validate = () =>
    run(async () => {
      const t = ts!;
      const id =
        t.id ??
        (await api<Timesheet>(base, { method: "POST", body: body(t) })).id;
      setTs(
        await api<Timesheet>(`${base}/${id}/validate`, {
          method: "POST",
          body: body(t),
        }),
      );
      setDirty(false);
      loadList();
      return "Pontajul este validat: zilele lucrate au trecut în calculul salariului.";
    });
  const unvalidate = () =>
    run(async () => {
      setTs(
        await api<Timesheet>(`${base}/${ts!.id}/unvalidate`, {
          method: "POST",
        }),
      );
      loadList();
      return "Validarea a fost revocată.";
    });
  const remove = () => {
    if (!window.confirm("Ștergeți pontajul?")) return;
    run(async () => {
      await api(`${base}/${ts!.id}`, { method: "DELETE" });
      setTs(null);
      setDirty(false);
      loadList();
      return "Pontajul a fost șters.";
    });
  };
  const toPayroll = () =>
    openTab({
      id: `payroll:${period}`,
      title: `Calcul salariu ${mm}`,
      kind: "payroll",
      params: { period },
    });

  const setHead = (patch: Partial<Timesheet>, refill = false) => {
    if (!ts) return;
    const next = { ...ts, ...patch };
    setTs(next);
    setDirty(true);
    if (refill) fill(next);
  };
  const setRow = (ri: number, cells: TsCell[]) => {
    if (!ts) return;
    setTs({
      ...ts,
      rows: ts.rows.map((r, i) =>
        i === ri ? { ...r, cells, totals: totalsOf(cells) } : r,
      ),
    });
    setDirty(true);
  };
  const setCell = (ri: number, day: number, cell: TsCell) =>
    ts &&
    setRow(
      ri,
      ts.rows[ri].cells.map((x, j) => (j === day - 1 ? cell : x)),
    );
  /** Aceleași ore în toate zilele lucrătoare ale rândului (de ex. 4,8 la 0,6 normă). */
  const setRowHours = (ri: number) => {
    if (!ts) return;
    const v = window.prompt(
      "Ore pe zi în toate zilele lucrătoare ale rândului (de ex. 8 sau 4,8):",
    );
    if (!v) return;
    const h = Number(v.replace(",", "."));
    if (!(h > 0 && h <= 24))
      return window.alert("Introduceți un număr de ore între 0 și 24.");
    setRow(
      ri,
      ts.rows[ri].cells.map((x, j) =>
        ts.days[j].in_period && !ts.days[j].rest && !x.c
          ? { c: "", h: String(h) }
          : x,
      ),
    );
  };
  const commit = () => {
    if (!edit || !ts) return setEdit(null);
    const cell = parseCell(
      edit.text,
      ts.codes.map((c) => c.code),
    );
    if (cell) setCell(edit.row, edit.day, cell);
    else
      window.alert(
        `„${edit.text}” nu este valid. Scrieți orele (8 sau 4,8) sau un cod: ${ts.codes.map((c) => c.code).join(", ")}.`,
      );
    setEdit(null);
  };

  const people = useMemo(() => (ts ? byPerson(ts.rows) : []), [ts]);
  const idx = useMemo(
    () => new Map(ts?.rows.map((r, i) => [r, i] as const) ?? []),
    [ts],
  );
  const inMonth = {
    min: `${period}-01`,
    max: `${period}-${String(ts?.days.length ?? 28).padStart(2, "0")}`,
  };

  return (
    <>
      <h1>
        Tabele de pontaj — {mm}
        {ts &&
          ` · nr. ${ts.doc_number ?? "(nou)"} ${validated ? "— validat" : ts.exists ? "— salvat" : "— nou"}`}
        {dirty && " *"}
      </h1>
      <div className="bar">
        <label htmlFor="ts-period" className="muted">
          Luna
        </label>
        <input
          id="ts-period"
          className="b"
          type="month"
          value={period}
          onChange={(e) => {
            if (e.target.value && guard()) {
              setDirty(false);
              setPeriod(e.target.value);
            }
          }}
        />
        {can(role, POSTING_ROLES) && (
          <button className="b primary" disabled={busy} onClick={create}>
            Creare
          </button>
        )}
        <span className="sp" />
        <button
          className="b"
          onClick={toPayroll}
          title="Deschide calculul salariului pentru luna pontajului"
        >
          Creare pe baza → Calculul salariului
        </button>
      </div>
      <Messages error={error} info={info} />
      <div className="table-scroll" style={{ maxHeight: 180 }}>
        <table className="grid">
          <thead>
            <tr>
              <th>Nr.</th>
              <th>Data</th>
              <th>Date pentru</th>
              <th>Perioada</th>
              {hasGrants && <th>Proiect</th>}
              <th>Rânduri</th>
              <th>Ore</th>
              <th>Stare</th>
            </tr>
          </thead>
          <tbody>
            {list.map((t) => (
              <tr
                key={t.id}
                className={ts?.id === t.id ? "sel" : ""}
                onClick={() => open(t.id)}
              >
                <td>{t.doc_number}</td>
                <td>{dmy(t.doc_date)}</td>
                <td>{t.period_label}</td>
                <td>
                  {dmy(t.period_from)} – {dmy(t.period_to)}
                </td>
                {hasGrants && <td>{t.grant_code ?? "toate"}</td>}
                <td className="num">{t.contracts}</td>
                <td className="num">{dec(t.hours)}</td>
                <td>{t.status === "validated" ? "validat" : "salvat"}</td>
              </tr>
            ))}
            {list.length === 0 && (
              <tr>
                <td colSpan={hasGrants ? 8 : 7} className="muted">
                  Niciun pontaj pe {mm}. „Creare” completează pontajul din
                  graficele de lucru ale angajaților.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>

      {ts && (
        <>
          <div className="bar" style={{ marginTop: 10 }}>
            {editable && (
              <>
                <button
                  className="b primary"
                  disabled={busy}
                  onClick={validate}
                >
                  Validează
                </button>
                <button className="b" disabled={busy} onClick={save}>
                  Salvează
                </button>
                <button
                  className="b"
                  disabled={busy}
                  onClick={() =>
                    (!dirty ||
                      window.confirm(
                        "Grila se reface din graficele de lucru; modificările din celule se pierd. Continuați?",
                      )) &&
                    fill(ts)
                  }
                >
                  Completează
                </button>
              </>
            )}
            {can(role, POSTING_ROLES) && validated && (
              <button className="b" disabled={busy} onClick={unvalidate}>
                Revocă validarea
              </button>
            )}
            {editable && ts.id && (
              <button className="b" disabled={busy} onClick={remove}>
                Șterge
              </button>
            )}
            <span className="sp" />
            <DocActions
              label="Time sheet pe angajat"
              hint="Câte o pagină pe angajat, cu descrierea implicării pe proiecte"
              run={run}
              onPrint={() =>
                printTimesheetFmt(ts, org?.name ?? "", org?.idno ?? "")
              }
              word={
                ts.id && !dirty
                  ? `/organizations/${orgId}/print/docx/timesheet/${ts.id}`
                  : undefined
              }
              excel={
                ts.id && !dirty
                  ? `/organizations/${orgId}/print/xlsx/timesheet/${ts.id}`
                  : undefined
              }
              file={`time-sheet-${ts.year}-${ts.month}`}
            />
            <DocActions
              label="Tabel de pontaj sumar"
              run={run}
              onPrint={() =>
                printTimesheet(ts, org?.name ?? "", org?.idno ?? "")
              }
              word={
                ts.id && !dirty
                  ? `/organizations/${orgId}/print/docx/timesheet-summary/${ts.id}`
                  : undefined
              }
              excel={
                ts.id && !dirty
                  ? `/organizations/${orgId}/print/xlsx/timesheet-summary/${ts.id}`
                  : undefined
              }
              file={`tabel-pontaj-${ts.year}-${ts.month}`}
            />
            {(!ts.id || dirty) && (
              <span className="muted small">Word și Excel — după salvare</span>
            )}
          </div>
          {hasGrants && (
            <div className="bar" style={{ margin: "6px 0" }}>
              <label title="Ca subdiviziunea din 1C: pontajul doar pentru angajații finanțați din proiect, cu partea lor de implicare">
                Proiect{" "}
                <select
                  className="b"
                  disabled={!editable}
                  value={ts.grant_id ?? ""}
                  onChange={(e) =>
                    setHead({ grant_id: e.target.value || null }, true)
                  }
                >
                  <option value="">
                    — toate proiectele și activitatea statutară —
                  </option>
                  {catalogs.grants.map((g) => (
                    <option key={g.id} value={g.id}>
                      {g.code} {g.title}
                    </option>
                  ))}
                </select>
              </label>
            </div>
          )}
          <details style={{ margin: "6px 0" }}>
            <summary className="muted">
              Datele documentului (număr, dată, perioadă, cine aprobă)
            </summary>
            <div
              style={{
                display: "flex",
                flexWrap: "wrap",
                gap: "6px 16px",
                alignItems: "center",
                margin: "6px 0",
              }}
            >
              <label>
                Număr{" "}
                <input
                  className="b"
                  size={6}
                  disabled={!editable}
                  value={ts.doc_number ?? ""}
                  placeholder="auto"
                  onChange={(e) => setHead({ doc_number: e.target.value })}
                />
              </label>
              <label>
                Data{" "}
                <input
                  className="b"
                  type="date"
                  disabled={!editable}
                  value={ts.doc_date}
                  onChange={(e) => setHead({ doc_date: e.target.value })}
                />
              </label>
              <label>
                Date pentru{" "}
                <select
                  className="b"
                  disabled={!editable}
                  value={ts.period_kind}
                  onChange={(e) =>
                    setHead(
                      { period_kind: e.target.value },
                      e.target.value !== "custom",
                    )
                  }
                >
                  {PERIODS.map(([k, l]) => (
                    <option key={k} value={k}>
                      {l}
                    </option>
                  ))}
                </select>
              </label>
              {ts.period_kind === "custom" ? (
                <>
                  <label>
                    De la{" "}
                    <input
                      className="b"
                      type="date"
                      disabled={!editable}
                      value={ts.period_from}
                      {...inMonth}
                      onChange={(e) => setHead({ period_from: e.target.value })}
                    />
                  </label>
                  <label>
                    până la{" "}
                    <input
                      className="b"
                      type="date"
                      disabled={!editable}
                      value={ts.period_to}
                      {...inMonth}
                      onChange={(e) => setHead({ period_to: e.target.value })}
                    />
                  </label>
                  {editable && (
                    <button className="b" onClick={() => fill(ts)}>
                      Aplică perioada
                    </button>
                  )}
                </>
              ) : (
                <span className="muted">
                  {dmy(ts.period_from)} – {dmy(ts.period_to)}
                </span>
              )}
            </div>
            <div
              style={{
                display: "flex",
                flexWrap: "wrap",
                gap: "6px 16px",
                margin: "6px 0",
              }}
            >
              <label>
                Aprobat: nume, prenume{" "}
                <input
                  className="b"
                  size={24}
                  disabled={!editable}
                  value={ts.approver_name ?? ""}
                  onChange={(e) => setHead({ approver_name: e.target.value })}
                />
              </label>
              <label>
                Funcția{" "}
                <input
                  className="b"
                  size={34}
                  disabled={!editable}
                  value={ts.approver_position ?? ""}
                  onChange={(e) =>
                    setHead({ approver_position: e.target.value })
                  }
                />
              </label>
              <label>
                Comentariu{" "}
                <input
                  className="b"
                  size={30}
                  disabled={!editable}
                  value={ts.comment ?? ""}
                  onChange={(e) => setHead({ comment: e.target.value })}
                />
              </label>
            </div>
          </details>
          {ts.rows.length === 0 ? (
            <div className="hint">
              Nu sunt contracte individuale de muncă active în perioada aleasă
              {ts.grant_id ? " finanțate din proiectul ales" : ""}.
            </div>
          ) : (
            <div className="table-scroll">
              <table className="grid timesheet">
                <thead>
                  <tr>
                    <th style={{ minWidth: 260 }}>Descrierea</th>
                    <th title="Număr total de ore lucrătoare (norma lunii)">
                      Ore normă
                    </th>
                    <th title="Număr total de zile lucrătoare">Zile normă</th>
                    {ts.days.map((d) => (
                      <th
                        key={d.day}
                        className={`${d.rest ? "rest" : ""} ${d.in_period ? "" : "out"}`}
                        title={d.holiday ?? undefined}
                      >
                        {d.day}
                        <div className="muted small">{d.weekday}</div>
                      </th>
                    ))}
                    <th>Ore lucrate</th>
                    <th>Zile lucrate</th>
                  </tr>
                </thead>
                {people.map((p) => {
                  const tot = dayTotals(p.rows, ts.days.length);
                  const hours = p.rows.reduce(
                    (s, r) => s + Number(r.totals.worked_hours),
                    0,
                  );
                  const days = new Set(
                    p.rows.flatMap((r) =>
                      r.cells
                        .map((c, i) =>
                          Number(c.h ?? 0) > 0 || WORKED.has(c.c) ? i : -1,
                        )
                        .filter((i) => i >= 0),
                    ),
                  ).size;
                  return (
                    <tbody key={p.person_id} className="tsperson">
                      {p.rows.map((r) => {
                        const ri = idx.get(r)!;
                        return (
                          <tr
                            key={`${r.contract_id}:${r.grant_id}:${r.budget_line_id}`}
                          >
                            <td className="small">
                              {editable ? (
                                <textarea
                                  aria-label={`Descrierea ${r.person_name}`}
                                  rows={2}
                                  style={{
                                    width: "100%",
                                    font: "inherit",
                                    resize: "vertical",
                                  }}
                                  value={r.description ?? ""}
                                  onChange={(e) => {
                                    setTs({
                                      ...ts,
                                      rows: ts.rows.map((x, i) =>
                                        i === ri
                                          ? {
                                              ...x,
                                              description: e.target.value,
                                            }
                                          : x,
                                      ),
                                    });
                                    setDirty(true);
                                  }}
                                />
                              ) : (
                                r.description
                              )}
                              {editable && (
                                <button
                                  className="b small"
                                  onClick={() => setRowHours(ri)}
                                  title="Aceleași ore în toate zilele lucrătoare ale rândului"
                                >
                                  ore/zi…
                                </button>
                              )}
                            </td>
                            <td className="num">{dec(r.norm_hours)}</td>
                            <td className="num">{r.norm_days}</td>
                            {ts.days.map((d) => {
                              const cell = r.cells[d.day - 1];
                              const editing =
                                edit?.row === ri && edit.day === d.day;
                              const ok = editable && d.in_period;
                              const text = cell.h ? dec(cell.h) : cell.c;
                              return (
                                <td
                                  key={d.day}
                                  className={`tscell ${d.rest ? "rest" : ""} ${d.in_period ? "" : "out"} ${cell.c ? "absent" : ""}`}
                                  onDoubleClick={() =>
                                    ok && setEdit({ row: ri, day: d.day, text })
                                  }
                                  onKeyDown={(e) => {
                                    if (!ok || editing) return;
                                    if (e.key === "Enter" || e.key === "F2")
                                      setEdit({ row: ri, day: d.day, text });
                                    else if (
                                      e.key.length === 1 &&
                                      !e.ctrlKey &&
                                      !e.altKey
                                    ) {
                                      e.preventDefault(); // altfel litera intră încă o dată în câmpul deschis
                                      setEdit({
                                        row: ri,
                                        day: d.day,
                                        text: e.key,
                                      });
                                    } else if (
                                      e.key === "Delete" ||
                                      e.key === "Backspace"
                                    ) {
                                      e.preventDefault();
                                      setCell(ri, d.day, { c: "", h: null });
                                    }
                                  }}
                                  tabIndex={0}
                                  title={
                                    ts.codes.find((c) => c.code === cell.c)
                                      ?.label ??
                                    d.holiday ??
                                    undefined
                                  }
                                >
                                  {editing ? (
                                    <input
                                      autoFocus
                                      size={3}
                                      value={edit.text}
                                      onChange={(e) =>
                                        setEdit({
                                          ...edit,
                                          text: e.target.value,
                                        })
                                      }
                                      onBlur={commit}
                                      onKeyDown={(e) => {
                                        e.stopPropagation();
                                        if (e.key === "Enter") commit();
                                        if (e.key === "Escape") setEdit(null);
                                      }}
                                    />
                                  ) : (
                                    text
                                  )}
                                </td>
                              );
                            })}
                            <td className="num">
                              {dec(r.totals.worked_hours)}
                            </td>
                            <td className="num">{r.totals.worked_days}</td>
                          </tr>
                        );
                      })}
                      <tr className="tstotal">
                        <td>
                          <b>Total per zi</b> — {p.person_name}
                        </td>
                        <td className="num">{dec(p.rows[0].norm_hours)}</td>
                        <td className="num">{p.rows[0].norm_days}</td>
                        {tot.map((v, i) => (
                          <td
                            key={i}
                            className={`num ${ts.days[i].rest ? "rest" : ""} ${v > 24 ? "err" : ""}`}
                          >
                            {v ? dec(v) : ""}
                          </td>
                        ))}
                        <td className="num">
                          <b>{dec(hours)}</b>
                        </td>
                        <td className="num">
                          <b>{days}</b>
                        </td>
                      </tr>
                    </tbody>
                  );
                })}
              </table>
            </div>
          )}
          <div className="hint">
            Scrieți în zi orele lucrate (<b>8</b>, <b>4,8</b>) sau un cod:{" "}
            {ts.codes.map((c) => (
              <span key={c.code}>
                <b>{c.code}</b> {c.label.toLowerCase()};{" "}
              </span>
            ))}
            Del golește ziua. Rândurile vin din graficul de lucru al angajatului
            {ngo ? " × partea de implicare în proiect" : ""}. La „Validează”
            zilele cu ore (și D, Dt) trec în calculul salariului.
          </div>
        </>
      )}
    </>
  );
}
