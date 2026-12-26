import { useCallback, useEffect, useState } from "react";
import { api } from "../../api/client";
import { Checkbox } from "../../components/Checkbox";
import { day } from "../../lib/format";
import { useAction } from "../../lib/useAction";
import {
  ADMIN_ROLES,
  POSTING_ROLES,
  can,
  tabForLink,
  useShell,
} from "../../shell/tabs";
import { Messages } from "./Messages";

interface Ev {
  id: string;
  type_code: string;
  kind: string;
  title: string;
  period_from: string;
  period_to: string;
  due_date: string;
  effective_due: string;
  shifted: boolean;
  state: string;
  cumulative: boolean;
  link_title: string | null;
  subscribed: boolean;
  days_before: number | null;
  manual_done: boolean;
  missing?: string[];
}
interface EvType {
  id: string;
  code: string;
  name: string;
  kind: string;
  periodicity: string;
  form_code: string | null;
  due_day: number;
  due_month_offset: number;
  cumulative: boolean;
  link_title: string | null;
  is_active: boolean;
  standard: boolean;
}
interface Hol {
  id: string;
  day: string;
  name: string;
  is_working: boolean;
  standard: boolean;
}

const KIND: Record<string, string> = {
  file: "depunere",
  pay: "plată",
  check: "verificare",
  salary: "salariu",
};
const PERIOD: Record<string, string> = {
  month: "lunar",
  quarter: "trimestrial",
  half: "semestrial",
  year: "anual",
};
const STATE: Record<string, string> = {
  done: "făcut",
  overdue: "restant",
  due_soon: "în curând",
  upcoming: "viitor",
};
const iso = (d: Date) => d.toISOString().slice(0, 10);

/** Calendarul termenelor: evenimente periodice cu termenul efectiv (mutat din zilele nelucrătoare), „Amintește-mi”,
 * tipuri de evenimente și zile nelucrătoare (administrare). */
export function DeadlineCalendarScreen() {
  const shell = useShell();
  const { orgId, role } = shell;
  const base = `/organizations/${orgId}/calendar`;
  const [events, setEvents] = useState<Ev[]>([]);
  const [types, setTypes] = useState<EvType[]>([]);
  const [holidays, setHolidays] = useState<Hol[]>([]);
  const [showDone, setShowDone] = useState(false);
  const [remind, setRemind] = useState(3);
  const [year, setYear] = useState(new Date().getFullYear());
  const [hol, setHol] = useState({ day: "", name: "", is_working: false });
  const [nt, setNt] = useState({
    code: "",
    name: "",
    kind: "file",
    periodicity: "quarter",
    due_day: 25,
    due_month_offset: 1,
    cumulative: false,
    link_title: "",
  });
  const { busy, error, info, run } = useAction();
  const admin = can(role, ADMIN_ROLES);
  const canMark = can(role, POSTING_ROLES);

  const load = useCallback(async () => {
    const from = new Date();
    from.setDate(from.getDate() - 45);
    const to = new Date();
    to.setDate(to.getDate() + 120);
    setEvents(
      await api<Ev[]>(
        `${base}/events?date_from=${iso(from)}&date_to=${iso(to)}`,
      ),
    );
    setTypes(await api<EvType[]>(`${base}/event-types`));
    setHolidays(await api<Hol[]>(`${base}/holidays?year=${year}`));
  }, [base, year]);
  useEffect(() => {
    load().catch(() => undefined);
  }, [load]);

  const call = (path: string, method: string, body?: unknown, msg?: string) =>
    run(async () => {
      await api(`${base}/${path}`, { method, body });
      await load();
      return msg;
    });

  const open = (e: Ev) =>
    e.link_title && shell.openTab(tabForLink(e.link_title));
  const visible = events.filter((e) => showDone || e.state !== "done");

  return (
    <>
      <h1>Calendarul termenelor</h1>
      <p className="muted">
        Termenele legale mutate pe zilele lucrătoare și „Amintește-mi” pe
        e-mail. Lista de lucru zilnică e în „Sarcinile contabilului”.
      </p>
      <Messages error={error} info={info} />
      <div className="bar">
        <Checkbox
          label="arată și cele făcute"
          checked={showDone}
          onChange={(e) => setShowDone(e.target.checked)}
        />
        <label>
          „Amintește-mi” cu{" "}
          <input
            type="number"
            min={0}
            max={60}
            value={remind}
            onChange={(e) =>
              setRemind(Math.max(0, Math.min(60, Number(e.target.value) || 0)))
            }
            style={{ width: 60 }}
          />{" "}
          zile înainte
        </label>
      </div>
      <table className="grid">
        <thead>
          <tr>
            <th>Termen</th>
            <th>Eveniment</th>
            <th>Tip</th>
            <th>Perioada</th>
            <th>Stare</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {visible.map((e) => (
            <tr key={e.id}>
              <td>
                {day(e.effective_due)}
                {e.shifted && (
                  <span
                    title={
                      e.effective_due < e.due_date
                        ? "Termen legal care nu se amână: ultima zi lucrătoare dinainte"
                        : "Ultima zi a termenului este nelucrătoare: termenul expiră în prima zi lucrătoare următoare (Codul fiscal, art. 129 pct. 8)"
                    }
                  >
                    {" "}
                    ← {day(e.due_date)}
                  </span>
                )}
              </td>
              <td>
                {e.title}
                {e.cumulative && " (cumulat)"}
                {e.missing && e.missing.length > 0 && (
                  <div className="late">Lipsește: {e.missing.join("; ")}</div>
                )}
              </td>
              <td>{KIND[e.kind] ?? e.kind}</td>
              <td>
                {day(e.period_from)} – {day(e.period_to)}
              </td>
              <td
                className={
                  e.state === "overdue"
                    ? "late"
                    : e.state === "done"
                      ? "ok"
                      : undefined
                }
              >
                {STATE[e.state] ?? e.state}
              </td>
              <td>
                {e.link_title && (
                  <button className="b" onClick={() => open(e)}>
                    {e.kind === "pay" ? "Ordin de plată" : "Deschide"}
                  </button>
                )}
                {e.state !== "done" &&
                  (e.subscribed ? (
                    <button
                      className="b"
                      onClick={() =>
                        call(
                          `events/${e.id}/subscribe`,
                          "DELETE",
                          undefined,
                          "Amintirea a fost anulată.",
                        )
                      }
                      disabled={busy}
                    >
                      Anulează amintirea ({e.days_before} z)
                    </button>
                  ) : (
                    <button
                      className="b"
                      onClick={() =>
                        call(
                          `events/${e.id}/subscribe`,
                          "POST",
                          { days_before: remind },
                          "Veți primi un e-mail la data amintirii.",
                        )
                      }
                      disabled={busy}
                    >
                      Amintește-mi
                    </button>
                  ))}
                {canMark && e.manual_done && e.state !== "done" && (
                  <button
                    className="b"
                    onClick={() => call(`events/${e.id}/done`, "POST")}
                    disabled={busy}
                  >
                    Gata
                  </button>
                )}
                {canMark && e.manual_done && e.state === "done" && (
                  <button
                    className="b"
                    onClick={() => call(`events/${e.id}/reopen`, "POST")}
                    disabled={busy}
                  >
                    Redeschide
                  </button>
                )}
              </td>
            </tr>
          ))}
          {visible.length === 0 && (
            <tr>
              <td colSpan={6}>Niciun eveniment în fereastra afișată.</td>
            </tr>
          )}
        </tbody>
      </table>

      <details>
        <summary>Tipuri de evenimente (setări)</summary>
        <table className="grid">
          <thead>
            <tr>
              <th>Cod</th>
              <th>Denumire</th>
              <th>Tip</th>
              <th>Periodicitate</th>
              <th>Termen</th>
              <th>Activ</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {types.map((t) => (
              <tr key={t.id}>
                <td>{t.code}</td>
                <td>{t.name}</td>
                <td>{KIND[t.kind] ?? t.kind}</td>
                <td>{PERIOD[t.periodicity] ?? t.periodicity}</td>
                <td>
                  ziua {t.due_day}, +{t.due_month_offset} luni
                  {t.form_code ? ` (din calendarul ${t.form_code})` : ""}
                </td>
                <td>{t.is_active ? "da" : "nu"}</td>
                <td>
                  {admin && (
                    <button
                      className="b"
                      disabled={busy}
                      onClick={() => {
                        const { id, standard, ...body } = t;
                        void id;
                        return t.standard
                          ? call("event-types", "POST", {
                              ...body,
                              is_active: !t.is_active,
                            })
                          : call(`event-types/${t.id}`, "PUT", {
                              ...body,
                              is_active: !t.is_active,
                            });
                      }}
                    >
                      {t.is_active ? "Dezactivează" : "Activează"}
                    </button>
                  )}
                  {admin && !t.standard && (
                    <button
                      className="b"
                      onClick={() => call(`event-types/${t.id}`, "DELETE")}
                      disabled={busy}
                    >
                      Șterge
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {admin && (
          <div className="bar">
            <input
              placeholder="Cod (ex. TL13)"
              value={nt.code}
              onChange={(e) => setNt({ ...nt, code: e.target.value })}
              aria-label="Cod"
              size={10}
            />
            <input
              placeholder="Denumire"
              value={nt.name}
              onChange={(e) => setNt({ ...nt, name: e.target.value })}
              aria-label="Denumire"
            />
            <select
              value={nt.kind}
              onChange={(e) => setNt({ ...nt, kind: e.target.value })}
              aria-label="Tip"
            >
              {Object.entries(KIND).map(([k, v]) => (
                <option key={k} value={k}>
                  {v}
                </option>
              ))}
            </select>
            <select
              value={nt.periodicity}
              onChange={(e) => setNt({ ...nt, periodicity: e.target.value })}
              aria-label="Periodicitate"
            >
              {Object.entries(PERIOD).map(([k, v]) => (
                <option key={k} value={k}>
                  {v}
                </option>
              ))}
            </select>
            <input
              type="number"
              min={1}
              max={31}
              value={nt.due_day}
              onChange={(e) =>
                setNt({ ...nt, due_day: Number(e.target.value) || 25 })
              }
              aria-label="Ziua termenului"
              style={{ width: 60 }}
            />
            <input
              type="number"
              min={0}
              max={12}
              value={nt.due_month_offset}
              onChange={(e) =>
                setNt({ ...nt, due_month_offset: Number(e.target.value) || 0 })
              }
              aria-label="Luni după perioadă"
              style={{ width: 60 }}
            />
            <Checkbox
              label="cumulat"
              checked={nt.cumulative}
              onChange={(e) => setNt({ ...nt, cumulative: e.target.checked })}
            />
            <input
              placeholder="Ecran de deschis (ex. TVA12)"
              value={nt.link_title}
              onChange={(e) => setNt({ ...nt, link_title: e.target.value })}
              aria-label="Ecran"
            />
            <button
              className="b primary"
              disabled={busy || !nt.code.trim() || !nt.name.trim()}
              onClick={() =>
                call(
                  "event-types",
                  "POST",
                  { ...nt, link_title: nt.link_title.trim() || null },
                  "Tipul a fost înregistrat.",
                )
              }
            >
              Adaugă tipul
            </button>
          </div>
        )}
        <div className="hint">
          Termenul: ziua din lună, la câte luni după sfârșitul perioadei.
          Tipurile standard se înlocuiesc (sau se dezactivează) printr-un tip
          propriu cu același cod.
        </div>
      </details>

      <details>
        <summary>Zile nelucrătoare (setări)</summary>
        <div className="bar">
          <label>
            Anul{" "}
            <input
              type="number"
              value={year}
              onChange={(e) => setYear(Number(e.target.value) || year)}
              style={{ width: 80 }}
            />
          </label>
        </div>
        <table className="grid">
          <thead>
            <tr>
              <th>Data</th>
              <th>Denumire</th>
              <th>Efect</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {holidays.map((h) => (
              <tr key={h.id}>
                <td>{day(h.day)}</td>
                <td>{h.name}</td>
                <td>
                  {h.is_working
                    ? "zi lucrătoare (anulează o zi liberă)"
                    : "zi nelucrătoare"}
                </td>
                <td>
                  {admin && !h.standard && (
                    <button
                      className="b"
                      onClick={() => call(`holidays/${h.id}`, "DELETE")}
                      disabled={busy}
                    >
                      Șterge
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {admin && (
          <div className="bar">
            <input
              type="date"
              value={hol.day}
              onChange={(e) => setHol({ ...hol, day: e.target.value })}
              aria-label="Data"
            />
            <input
              placeholder="Denumire"
              value={hol.name}
              onChange={(e) => setHol({ ...hol, name: e.target.value })}
              aria-label="Denumire zi"
            />
            <Checkbox
              label="zi lucrătoare (anulează o zi liberă / sâmbătă lucrată)"
              checked={hol.is_working}
              onChange={(e) => setHol({ ...hol, is_working: e.target.checked })}
            />
            <button
              className="b primary"
              disabled={busy || !hol.day || !hol.name.trim()}
              onClick={() =>
                call("holidays", "POST", hol, "Ziua a fost adăugată.")
              }
            >
              Adaugă
            </button>
          </div>
        )}
        <div className="hint">
          Lista standard 2026–2027 (Codul muncii, art. 111) nu include zilele
          mutate prin hotărâre de guvern: adăugați-le aici. Termenul care cade
          într-o zi nelucrătoare expiră în prima zi lucrătoare următoare.
        </div>
      </details>
    </>
  );
}
