import { useCallback, useEffect, useState } from "react";
import { api } from "../../api/client";
import { day } from "../../lib/format";
import { useAction } from "../../lib/useAction";
import { ADMIN_ROLES, POSTING_ROLES, can, useShell } from "../../shell/tabs";
import { Messages } from "./Messages";
import { Checkbox } from "../../components/Checkbox";

interface Task {
  id: string;
  title: string;
  due_date: string;
  status: string;
  is_private: boolean;
  calendar_id: string | null;
  days_left: number;
  owner_user_id: string;
}
interface Template {
  id: string;
  title: string;
  recurrence: string;
  is_active: boolean | null;
  standard: boolean;
}

const STATUS_LABEL: Record<string, string> = {
  open: "deschisă",
  overdue: "restantă",
  done: "îndeplinită",
  skipped: "omisă",
};

/** Sarcini și termene: termenele din calendarul raportărilor, sarcinile lunii din șabloane, sarcini proprii. */
/** „FREQ=MONTHLY;BYMONTHDAY=5” → „lunar, ziua 5”. */
function ruleText(r: string): string {
  const p = Object.fromEntries(r.split(";").map((x) => x.split("=")));
  const day = p.BYMONTHDAY ? `ziua ${p.BYMONTHDAY}` : "";
  if (p.FREQ === "MONTHLY") return `lunar, ${day}`;
  if (p.FREQ === "YEARLY")
    return `anual, ${day}${p.BYMONTH ? `.${String(p.BYMONTH).padStart(2, "0")}` : ""}`;
  return r;
}

export function TasksScreen() {
  const { orgId, role } = useShell();
  const [tasks, setTasks] = useState<Task[]>([]);
  const [templates, setTemplates] = useState<Template[]>([]);
  const [showClosed, setShowClosed] = useState(false);
  const [title, setTitle] = useState("");
  const [due, setDue] = useState("");
  const [tplTitle, setTplTitle] = useState("");
  const [tplFreq, setTplFreq] = useState<"MONTHLY" | "YEARLY">("MONTHLY");
  const [tplDay, setTplDay] = useState(5);
  const [tplMonth, setTplMonth] = useState(12);
  const tplRule =
    tplFreq === "MONTHLY"
      ? `FREQ=MONTHLY;BYMONTHDAY=${tplDay}`
      : `FREQ=YEARLY;BYMONTH=${tplMonth};BYMONTHDAY=${tplDay}`;
  const [people, setPeople] = useState<{ id: string; name: string }[]>([]);
  const { busy, error, info, run } = useAction();
  const base = `/organizations/${orgId}`;
  const canEdit = can(role, POSTING_ROLES);
  const canTemplates = can(role, ADMIN_ROLES);

  const load = useCallback(async () => {
    setTasks(await api<Task[]>(`${base}/tasks`));
    setTemplates(await api<Template[]>(`${base}/task-templates`));
    if (canEdit)
      setPeople(
        await api<{ id: string; name: string }[]>(`${base}/tasks/assignees`),
      );
  }, [base, canEdit]);
  useEffect(() => {
    load();
  }, [load]);

  const act = (id: string, what: "done" | "skip" | "reopen") =>
    run(async () => {
      await api(`${base}/tasks/${id}/${what}`, { method: "POST" });
      await load();
    });

  const assign = (id: string, userId: string) =>
    run(async () => {
      await api(`${base}/tasks/${id}/assign`, {
        method: "POST",
        body: { user_id: userId },
      });
      await load();
      return "Sarcina a fost atribuită (destinatarul primește e-mail dacă are notificările active).";
    });

  const add = () =>
    run(async () => {
      await api(`${base}/tasks`, {
        method: "POST",
        body: { title: title.trim(), due_date: due },
      });
      setTitle("");
      setDue("");
      await load();
    });

  const syncCalendar = () =>
    run(async () => {
      const created = await api<Task[]>(`${base}/tasks/sync-calendar`, {
        method: "POST",
      });
      await load();
      return created.length
        ? `Sarcini noi din calendarul raportărilor: ${created.length}.`
        : "Calendarul este la zi.";
    });

  const generate = () =>
    run(async () => {
      const created = await api<Task[]>(`${base}/tasks/generate`, {
        method: "POST",
        body: {},
      });
      await load();
      return created.length
        ? `Sarcini noi din șabloane: ${created.length}.`
        : "Sarcinile lunii există deja.";
    });

  const addTemplate = () =>
    run(async () => {
      await api(`${base}/task-templates`, {
        method: "POST",
        body: { title: tplTitle.trim(), recurrence: tplRule },
      });
      setTplTitle("");
      await load();
    });

  const removeTemplate = (id: string) =>
    run(async () => {
      await api(`${base}/task-templates/${id}`, { method: "DELETE" });
      await load();
    });

  const visible = tasks.filter(
    (t) => showClosed || t.status === "open" || t.status === "overdue",
  );

  return (
    <>
      <h1>Sarcini și termene</h1>
      <p className="muted">
        Sarcinile proprii ale echipei (cine, ce, până când) și cele repetate
        lunar. Termenele legale sunt în „Sarcinile contabilului”.
      </p>
      <Messages error={error} info={info} />
      <div className="bar">
        {canEdit && (
          <>
            <button className="b" onClick={syncCalendar} disabled={busy}>
              Termene din calendarul raportărilor
            </button>
            <button className="b" onClick={generate} disabled={busy}>
              Sarcinile lunii din șabloane
            </button>
          </>
        )}
        <Checkbox
          label="arată și cele închise"
          checked={showClosed}
          onChange={(e) => setShowClosed(e.target.checked)}
        />
      </div>
      <table className="grid">
        <thead>
          <tr>
            <th>Termen</th>
            <th>Sarcina</th>
            <th>Stare</th>
            <th>Responsabil</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {visible.map((t) => (
            <tr key={t.id}>
              <td>{day(t.due_date)}</td>
              <td>
                {t.title}
                {t.is_private && " 🔒"}
              </td>
              <td
                className={
                  t.status === "overdue"
                    ? "late"
                    : t.status === "done"
                      ? "ok"
                      : undefined
                }
              >
                {STATUS_LABEL[t.status] ?? t.status}
              </td>
              <td>
                {canEdit &&
                !t.is_private &&
                (t.status === "open" || t.status === "overdue") ? (
                  <select
                    value={t.owner_user_id}
                    onChange={(e) => assign(t.id, e.target.value)}
                    disabled={busy}
                    aria-label="Responsabil"
                  >
                    {people.map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.name}
                      </option>
                    ))}
                  </select>
                ) : (
                  (people.find((p) => p.id === t.owner_user_id)?.name ?? "")
                )}
              </td>
              <td>
                {canEdit && (t.status === "open" || t.status === "overdue") && (
                  <>
                    <button
                      className="b"
                      onClick={() => act(t.id, "done")}
                      disabled={busy}
                    >
                      Gata
                    </button>
                    <button
                      className="b"
                      onClick={() => act(t.id, "skip")}
                      disabled={busy}
                    >
                      Omite
                    </button>
                  </>
                )}
                {canEdit && (t.status === "done" || t.status === "skipped") && (
                  <button
                    className="b"
                    onClick={() => act(t.id, "reopen")}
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
              <td colSpan={5}>Nicio sarcină deschisă.</td>
            </tr>
          )}
        </tbody>
      </table>
      {canEdit && (
        <div className="bar">
          <input
            placeholder="Sarcină nouă"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            aria-label="Sarcină nouă"
          />
          <input
            type="date"
            value={due}
            onChange={(e) => setDue(e.target.value)}
            aria-label="Termen"
          />
          <button
            className="b primary"
            onClick={add}
            disabled={busy || !title.trim() || !due}
          >
            Adaugă
          </button>
        </div>
      )}

      <h2>Șabloane recurente</h2>
      <table className="grid">
        <thead>
          <tr>
            <th>Șablon</th>
            <th>Regulă</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {templates.map((t) => (
            <tr key={t.id}>
              <td>{t.title}</td>
              <td>{ruleText(t.recurrence)}</td>
              <td>
                {canTemplates && !t.standard && (
                  <button
                    className="b"
                    onClick={() => removeTemplate(t.id)}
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
      {canTemplates && (
        <div className="bar">
          <input
            placeholder="Denumire"
            value={tplTitle}
            onChange={(e) => setTplTitle(e.target.value)}
            aria-label="Denumire șablon"
          />
          <select
            value={tplFreq}
            onChange={(e) => setTplFreq(e.target.value as "MONTHLY" | "YEARLY")}
            aria-label="Repetare"
          >
            <option value="MONTHLY">lunar</option>
            <option value="YEARLY">anual</option>
          </select>
          {tplFreq === "YEARLY" && (
            <label>
              luna{" "}
              <input
                type="number"
                min={1}
                max={12}
                value={tplMonth}
                onChange={(e) => setTplMonth(Number(e.target.value) || 12)}
              />
            </label>
          )}
          <label>
            ziua{" "}
            <input
              type="number"
              min={1}
              max={31}
              value={tplDay}
              onChange={(e) => setTplDay(Number(e.target.value) || 5)}
            />
          </label>
          <button
            className="b primary"
            onClick={addTemplate}
            disabled={busy || !tplTitle.trim()}
          >
            Adaugă șablon
          </button>
        </div>
      )}
    </>
  );
}
