import { useCallback, useEffect, useState } from "react";
import { api } from "../../api/client";
import { Checkbox } from "../../components/Checkbox";
import { useAction } from "../../lib/useAction";
import { ADMIN_ROLES, can, useShell } from "../../shell/tabs";
import { Messages } from "./Messages";

interface Preferences {
  enabled: boolean;
  days_before: number;
  daily_digest: boolean;
  notify_tasks: boolean;
  notify_calendar: boolean;
  notify_assignment: boolean;
  salary_reminder: boolean;
  salary_day: number;
  email: string;
  smtp_configured: boolean;
  sender: string;
}
interface LogRow {
  id: string;
  recipient: string;
  kind: string;
  subject: string;
  status: string;
  attempts: number;
  error: string | null;
  created_at: string;
  sent_at: string | null;
  next_attempt_at: string | null;
}

const STATUS_LABEL: Record<string, string> = { queued: "în coadă", sent: "trimis", retry: "se reîncearcă", failed: "eșuat" };
const KIND_LABEL: Record<string, string> = {
  task_due: "sarcină apropiată",
  task_overdue: "sarcină restantă",
  calendar_due: "termen de raportare",
  calendar_overdue: "raportare restantă",
  assignment: "atribuire",
  digest: "rezumat zilnic",
  test: "test",
};

const stamp = (v: string | null) => (v ? new Date(v).toLocaleString("ro-RO") : "");

/** Notificări pe e-mail: preferințele utilizatorului curent, mesaj de test și jurnalul trimiterilor. */
export function NotificationsScreen() {
  const { orgId, role } = useShell();
  const base = `/organizations/${orgId}/notifications`;
  const [pref, setPref] = useState<Preferences | null>(null);
  const [log, setLog] = useState<LogRow[]>([]);
  const { busy, error, info, run } = useAction();
  const isAdmin = can(role, ADMIN_ROLES);

  const load = useCallback(async () => {
    setPref(await api<Preferences>(`${base}/preferences`));
    setLog(await api<LogRow[]>(`${base}/log`));
  }, [base]);
  useEffect(() => {
    load().catch(() => undefined);
  }, [load]);

  const set = <K extends keyof Preferences>(key: K, value: Preferences[K]) => pref && setPref({ ...pref, [key]: value });

  const save = () =>
    run(async () => {
      if (!pref) return;
      const { enabled, days_before, daily_digest, notify_tasks, notify_calendar, notify_assignment, salary_reminder, salary_day } = pref;
      setPref(await api<Preferences>(`${base}/preferences`, { method: "PUT", body: { enabled, days_before, daily_digest, notify_tasks, notify_calendar, notify_assignment, salary_reminder, salary_day } }));
      return "Preferințele au fost salvate.";
    });

  const test = () =>
    run(async () => {
      const r = await api<LogRow>(`${base}/test`, { method: "POST" });
      await load();
      return r.status === "sent" ? `Mesajul de test a fost trimis la ${r.recipient}.` : `Trimiterea a eșuat: ${r.error ?? r.status}`;
    });

  const scan = () =>
    run(async () => {
      const r = await api<{ queued: number; sent: number; failed: number }>(`${base}/run`, { method: "POST" });
      await load();
      return `Mesaje noi: ${r.queued}; trimise: ${r.sent}; cu eroare: ${r.failed}.`;
    });

  const retry = (id: string) =>
    run(async () => {
      await api(`${base}/log/${id}/retry`, { method: "POST" });
      await load();
    });

  if (!pref) return <h1>Notificări</h1>;

  return (
    <>
      <h1>Notificări pe e-mail</h1>
      <Messages error={error} info={info} />
      {!pref.smtp_configured && (
        <div className="hint">
          Serverul SMTP nu este configurat: setați <code>SMTP_HOST</code>, <code>SMTP_FROM</code> (și, după caz, <code>SMTP_USER</code>, <code>SMTP_PASSWORD</code>) în <code>.env</code> și reporniți serviciile.
        </div>
      )}
      <h2>Preferințele mele ({pref.email})</h2>
      <div className="bar">
        <Checkbox label="primesc notificări pe e-mail" checked={pref.enabled} onChange={(e) => set("enabled", e.target.checked)} />
      </div>
      <div className="bar">
        <label>
          Cu câte zile înainte de termen{" "}
          <input type="number" min={0} max={60} value={pref.days_before} onChange={(e) => set("days_before", Math.max(0, Math.min(60, Number(e.target.value) || 0)))} style={{ width: 70 }} />
        </label>
      </div>
      <div className="check-group">
        <Checkbox label="sarcini cu termen apropiat sau depășit" checked={pref.notify_tasks} onChange={(e) => set("notify_tasks", e.target.checked)} />
        <Checkbox label="termene de raportare (IPC21, TVA12 și celelalte din calendar)" checked={pref.notify_calendar} onChange={(e) => set("notify_calendar", e.target.checked)} />
        <Checkbox label="sarcini care îmi sunt atribuite" checked={pref.notify_assignment} onChange={(e) => set("notify_assignment", e.target.checked)} />
        <Checkbox label="amintește-mi lunar să îmi iau salariul de la această firmă" checked={pref.salary_reminder} onChange={(e) => set("salary_reminder", e.target.checked)} />
        {pref.salary_reminder && (
          <label>în ziua <input type="number" min={1} max={28} value={pref.salary_day} onChange={(e) => set("salary_day", Math.max(1, Math.min(28, Number(e.target.value) || 5)))} style={{ width: 60 }} /> a lunii</label>
        )}
        <Checkbox label="un singur rezumat zilnic în loc de mesaje separate" checked={pref.daily_digest} onChange={(e) => set("daily_digest", e.target.checked)} />
      </div>
      <div className="bar">
        <button className="b primary" onClick={save} disabled={busy}>
          Salvează
        </button>
        <button className="b" onClick={test} disabled={busy || !pref.smtp_configured}>
          Trimite test
        </button>
        {isAdmin && (
          <button className="b" onClick={scan} disabled={busy || !pref.smtp_configured}>
            Verifică și trimite acum
          </button>
        )}
      </div>
      <div className="hint">Mesajele pleacă de la {pref.sender || "—"}. Fiecare eveniment se trimite o singură dată; restanțele se repetă săptămânal.</div>

      <h2>Jurnalul trimiterilor{isAdmin ? " (toată organizația)" : ""}</h2>
      <table className="grid">
        <thead>
          <tr>
            <th>Data</th>
            <th>Destinatar</th>
            <th>Tip</th>
            <th>Subiect</th>
            <th>Stare</th>
            <th>Încercări</th>
            <th>Eroare</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {log.map((r) => (
            <tr key={r.id}>
              <td>{stamp(r.sent_at ?? r.created_at)}</td>
              <td>{r.recipient}</td>
              <td>{KIND_LABEL[r.kind] ?? r.kind}</td>
              <td>{r.subject}</td>
              <td className={r.status === "failed" ? "late" : r.status === "sent" ? "ok" : undefined}>
                {STATUS_LABEL[r.status] ?? r.status}
                {r.status === "retry" && r.next_attempt_at ? ` (${stamp(r.next_attempt_at)})` : ""}
              </td>
              <td>{r.attempts}</td>
              <td>{r.error}</td>
              <td>
                {isAdmin && (r.status === "failed" || r.status === "retry") && (
                  <button className="b" onClick={() => retry(r.id)} disabled={busy}>
                    Reia
                  </button>
                )}
              </td>
            </tr>
          ))}
          {log.length === 0 && (
            <tr>
              <td colSpan={8}>Nicio trimitere încă.</td>
            </tr>
          )}
        </tbody>
      </table>
    </>
  );
}
