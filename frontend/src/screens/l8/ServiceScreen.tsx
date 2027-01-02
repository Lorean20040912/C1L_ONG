import { useEffect, useRef, useState } from "react";
import { api, apiDownload } from "../../api/client";
import { useAction } from "../../lib/useAction";
import { ADMIN_ROLES, can, useShell } from "../../shell/tabs";
import { Messages } from "../admin/Messages";
import { Field, Tabs, fmtDateTime, useOrgApi } from "./ui";

const TABS: [string, string][] = [
  ["marked", "Obiecte marcate"], ["duplicates", "Duplicate"], ["ban", "Interzicerea modificării"], ["backup", "Copie de rezervă"], ["integrity", "Verificare"],
  ["jobs", "Sarcini"], ["active", "Utilizatori activi"], ["lock", "Blocare"], ["convolution", "Convoluția bazei"],
];

/** 12.2 Service: ștergerea marcatelor, duplicate, data interzicerii, backup, verificare, sarcini, utilizatori activi, blocare, convoluție. */
export function ServiceScreen({ initialTab }: { initialTab?: string }) {
  const { role } = useShell();
  const [tab, setTab] = useState(initialTab && TABS.some(([k]) => k === initialTab) ? initialTab : "marked");
  const admin = role === "admin";
  return (
    <>
      <h1>Service și administrare</h1>
      {!can(role, ADMIN_ROLES) && <div className="hint">Funcțiile de service sunt rezervate contabilului-șef și administratorului.</div>}
      <Tabs tabs={TABS} active={tab} onChange={setTab} />
      {tab === "marked" && <Marked />}
      {tab === "duplicates" && <Duplicates />}
      {tab === "ban" && <Ban />}
      {tab === "backup" && <Backup admin={admin} />}
      {tab === "integrity" && <Integrity />}
      {tab === "jobs" && <Jobs />}
      {tab === "active" && <Active admin={admin} />}
      {tab === "lock" && <Lock admin={admin} />}
      {tab === "convolution" && <Convolution admin={admin} />}
    </>
  );
}

interface Marked { id: string; entity_table: string; label: string; references: { table: string; count: number }[]; deletable: boolean }

function Marked() {
  const { orgId } = useShell();
  const { data, reload, error: e0 } = useOrgApi<Marked[]>("/service/marked");
  const { busy, error, info, run } = useAction();
  const [pick, setPick] = useState<Set<string>>(new Set());
  return (
    <>
      <Messages error={error ?? e0} info={info} />
      <p className="hint">Aici ajung documentele și fișele șterse cu butonul „🗑 Șterge” din liste (Bancă și casă, Facturi, Depozit, Toate documentele). Le puteți readuce sau șterge definitiv. Cele folosite în alte documente nu se șterg.</p>
      <table className="grid">
        <thead><tr><th /><th>Ce este</th><th>Tipul</th><th>Folosit în</th></tr></thead>
        <tbody>
          {data?.map((m) => (
            <tr key={m.id}>
              <td><input type="checkbox" checked={pick.has(m.id)} onChange={() => { const n = new Set(pick); n.has(m.id) ? n.delete(m.id) : n.add(m.id); setPick(n); }} /></td>
              <td>{m.label}</td><td>{TABLES[m.entity_table] ?? m.entity_table}</td>
              <td>{m.deletable ? "—" : m.references.map((r) => (r.count === 1 ? (TABLES[r.table] ?? r.table) : `${TABLES[r.table] ?? r.table}: ${r.count}`)).join(", ")}</td>
            </tr>
          ))}
          {data && !data.length && <tr><td colSpan={4} className="empty">Nu e nimic marcat pentru ștergere.</td></tr>}
        </tbody>
      </table>
      <div className="bar">
        <button className="b" disabled={busy || !pick.size} onClick={() => run(async () => { for (const id of pick) { if (id.startsWith("doc:")) await api(`/organizations/${orgId}/documents/${id.slice(4)}/deletion-mark`, { method: "POST", body: { mark: false } }); else await api(`/organizations/${orgId}/service/marked/${id}`, { method: "DELETE" }); } const n = pick.size; setPick(new Set()); await reload(); return `Readuse: ${n}. Documentele readuse sunt neînregistrate — deschideți-le și apăsați „Înregistrează” dacă trebuie.`; })}>↺ Readu bifatele</button>
        <button className="b" disabled={busy || !pick.size} onClick={() => run(async () => { const r = await api<{ deleted: number; blocked: unknown[] }>(`/organizations/${orgId}/service/marked/delete`, { method: "POST", body: { ids: [...pick] } }); setPick(new Set()); await reload(); return `Șterse: ${r.deleted}; blocate de referințe: ${r.blocked.length}.`; })}>Șterge definitiv bifatele</button>
        <button className="b" disabled={busy || !data?.length} onClick={() => confirm("Se șterg definitiv toate cele marcate (în afară de cele folosite în alte documente). Nu se mai pot readuce. Continuați?") && run(async () => { const r = await api<{ deleted: number; blocked: unknown[] }>(`/organizations/${orgId}/service/marked/delete`, { method: "POST", body: {} }); await reload(); return `Șterse: ${r.deleted}; blocate de referințe: ${r.blocked.length}.`; })}>Șterge definitiv toate</button>
      </div>
    </>
  );
}

interface Group { key: string; items: { id: string; label: string; idno: string | null; references: number }[] }
const TABLES: Record<string, string> = {
  documents: "Document",
  counterparties: "Contrapartidă",
  stock_items: "Bun / material",
  persons: "Persoană",
  departments: "Subdiviziune",
  entry_lines: "Formule contabile",
  fixed_assets: "Mijloc fix",
};
function Duplicates() {
  const { orgId } = useShell();
  const [dir, setDir] = useState("counterparties");
  const { data, reload, error: e0 } = useOrgApi<Group[]>(`/service/duplicates?directory=${dir}`);
  const { busy, error, info, run } = useAction();
  return (
    <>
      <Messages error={error ?? e0} info={info} />
      <div className="bar">
        <select value={dir} onChange={(e) => setDir(e.target.value)} aria-label="Director">
          <option value="counterparties">Contrapartide</option><option value="stock_items">Materiale</option><option value="persons">Persoane</option><option value="departments">Subdiviziuni</option>
        </select>
      </div>
      {data?.length === 0 && <p>✔ Nu s-au găsit duplicate.</p>}
      {data?.map((g) => (
        <div key={g.key} className="card" style={{ border: "1px solid var(--border)", padding: 8, marginBottom: 8 }}>
          <b>{g.key}</b>
          {g.items.map((i) => (
            <div key={i.id} className="bar">
              <span style={{ flex: 1 }}>{i.label} {i.idno ? `(${i.idno})` : ""} · {i.references} referințe</span>
              <button className="b" disabled={busy} onClick={() => confirm(`Păstrați „${i.label}” și comasați celelalte în el?`) && run(async () => { const r = await api<{ references_moved: number }>(`/organizations/${orgId}/service/duplicates/merge`, { method: "POST", body: { directory: dir, keep_id: i.id, remove_ids: g.items.filter((x) => x.id !== i.id).map((x) => x.id) } }); await reload(); return `Comasat; referințe mutate: ${r.references_moved}.`; })}>Păstrează acesta</button>
            </div>
          ))}
        </div>
      ))}
    </>
  );
}

interface BanInfo { organization: { ban_date: string | null; note: string | null }; users: { user_id: string; user_name: string; ban_date: string | null }[]; effective_for_me: string | null; minimum_allowed: string | null }
function Ban() {
  const { orgId } = useShell();
  const { data, reload, error: e0 } = useOrgApi<BanInfo>("/service/modification-ban");
  const [date, setDate] = useState("");
  const [note, setNote] = useState("");
  const { error, info, run } = useAction();
  const save = (ban_date: string | null) => run(async () => { await api(`/organizations/${orgId}/service/modification-ban`, { method: "PUT", body: { ban_date, note: note || null } }); await reload(); return "Data interzicerii a fost salvată."; });
  return (
    <>
      <Messages error={error ?? e0} info={info} />
      <p>Înregistrările și anulările la sau înainte de această dată sunt interzise tuturor utilizatorilor (excepții pe utilizator se pot seta prin API).</p>
      <p><b>Acum:</b> {data?.organization.ban_date ?? "nesetată"} {data?.minimum_allowed ? `(minim ${data.minimum_allowed}, convoluție)` : ""}</p>
      <div className="bar">
        <input type="date" value={date} onChange={(e) => setDate(e.target.value)} aria-label="Data" />
        <input value={note} onChange={(e) => setNote(e.target.value)} placeholder="Notă" />
        <button className="b primary" disabled={!date} onClick={() => save(date)}>Setează</button>
        <button className="b" onClick={() => save(null)}>Elimină</button>
      </div>
    </>
  );
}

interface Backup { id: string; kind: string; filename: string; size_bytes: number; rows_count: number; tables_count: number; created_at: string }
function Backup({ admin }: { admin: boolean }) {
  const { orgId } = useShell();
  const { data, reload, error: e0 } = useOrgApi<Backup[]>(admin ? "/service/backups" : null);
  const file = useRef<HTMLInputElement>(null);
  const [mode, setMode] = useState("replace");
  const [confirmText, setConfirmText] = useState("");
  const { busy, error, info, run } = useAction();
  if (!admin) return <p className="hint">Copia de rezervă și restabilirea sunt rezervate administratorului.</p>;
  const upload = () =>
    run(async () => {
      const f = file.current?.files?.[0];
      if (!f) throw new Error("Alegeți fișierul");
      const fd = new FormData();
      fd.append("file", f);
      fd.append("confirm", confirmText);
      fd.append("mode", mode);
      const token = localStorage.getItem("contahub.access");
      const res = await fetch(`/api/organizations/${orgId}/service/backups/restore-upload`, { method: "POST", body: fd, headers: token ? { Authorization: `Bearer ${token}` } : {} });
      const body = await res.json();
      if (!res.ok) throw new Error(typeof body.detail === "string" ? body.detail : "Importul a eșuat");
      await reload();
      return `Import terminat: ${body.rows} rânduri în ${body.tables} tabele.`;
    });
  return (
    <>
      <Messages error={error ?? e0} info={info} />
      <div className="bar">
        <button className="b primary" disabled={busy} onClick={() => run(async () => { await api(`/organizations/${orgId}/service/backups`, { method: "POST" }); await reload(); return "Copia de rezervă a fost creată."; })}>Creează copie de rezervă</button>
        <button className="b" disabled={busy} onClick={() => run(() => apiDownload(`/organizations/${orgId}/service/backups/portable`, "contahub-portabil.chb.gz").then(() => "Pachetul pentru alt calculator a fost descărcat."))}>Pachet pentru alt calculator</button>
      </div>
      <table className="grid">
        <thead><tr><th>Fișier</th><th>Tip</th><th>Rânduri</th><th>Mărime</th><th>Data</th><th /></tr></thead>
        <tbody>
          {data?.map((b) => (
            <tr key={b.id}>
              <td>{b.filename}</td><td>{b.kind}</td><td>{b.rows_count}</td><td>{(b.size_bytes / 1024).toFixed(0)} KB</td><td>{fmtDateTime(b.created_at)}</td>
              <td>
                <button className="link" onClick={() => apiDownload(`/organizations/${orgId}/service/backups/${b.id}/download`, b.filename)}>Descarcă</button>{" "}
                <button className="link" onClick={() => { const c = prompt("Restabilirea ÎNLOCUIEȘTE datele organizației. Introduceți IDNO pentru confirmare:"); if (c) run(async () => { const fd = new FormData(); fd.append("confirm", c); const token = localStorage.getItem("contahub.access"); const res = await fetch(`/api/organizations/${orgId}/service/backups/${b.id}/restore`, { method: "POST", body: fd, headers: token ? { Authorization: `Bearer ${token}` } : {} }); const body = await res.json(); if (!res.ok) throw new Error(body.detail); await reload(); return "Baza a fost restabilită (copie de siguranță creată automat)."; }); }}>Restabilește</button>{" "}
                <button className="link" onClick={() => run(async () => { await api(`/organizations/${orgId}/service/backups/${b.id}`, { method: "DELETE" }); await reload(); })}>Șterge</button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <h3>Import bază din fișier</h3>
      <div className="bar">
        <input type="file" ref={file} accept=".gz" />
        <select value={mode} onChange={(e) => setMode(e.target.value)}><option value="replace">Înlocuiește datele</option><option value="merge">Adaugă ce lipsește</option></select>
        <input value={confirmText} onChange={(e) => setConfirmText(e.target.value)} placeholder="IDNO pentru confirmare" />
        <button className="b" disabled={busy} onClick={upload}>Importă</button>
      </div>
    </>
  );
}

interface Check { code: string; title: string; ok: boolean; count: number; samples: string[]; fixable: boolean }
function Integrity() {
  const { orgId } = useShell();
  const { data, reload, error: e0 } = useOrgApi<{ ok: boolean; checks: Check[] }>("/service/integrity");
  const { busy, error, info, run } = useAction();
  return (
    <>
      <Messages error={error ?? e0} info={info} />
      <div className="bar">
        <button className="b" onClick={reload}>Verifică din nou</button>
        <button className="b" disabled={busy} onClick={() => run(async () => { await api(`/organizations/${orgId}/service/integrity/fix`, { method: "POST" }); await reload(); return "Totalurile au fost reconstruite din înregistrări."; })}>Reconstruiește totalurile</button>
      </div>
      <table className="grid">
        <thead><tr><th /><th>Verificare</th><th>Probleme</th></tr></thead>
        <tbody>{data?.checks.map((c) => <tr key={c.code}><td>{c.ok ? "✔" : "✘"}</td><td>{c.title}</td><td>{c.ok ? "" : `${c.count} (${c.samples.join(", ")})`}</td></tr>)}</tbody>
      </table>
    </>
  );
}

interface Job { id: string; title: string; status: string; result: unknown; error: string | null; created_at: string }
interface Routine { code: string; title: string; enabled: boolean; interval_minutes: number; last_run_at: string | null; last_status: string | null }
function Jobs() {
  const { orgId } = useShell();
  const jobs = useOrgApi<Job[]>("/service/jobs");
  const routines = useOrgApi<Routine[]>("/service/routine-jobs");
  const { busy, error, info, run } = useAction();
  const kinds: [string, string][] = [["integrity_check", "Verificare integritate"], ["rebuild_totals", "Reconstruire totaluri"], ["find_duplicates", "Căutare duplicate"], ["cleanup_sessions", "Curățare sesiuni"]];
  return (
    <>
      <Messages error={error ?? jobs.error} info={info} />
      <h3>Sarcini de reglementare</h3>
      <table className="grid">
        <thead><tr><th>Sarcină</th><th>Activă</th><th>Interval (min)</th><th>Ultima rulare</th></tr></thead>
        <tbody>
          {routines.data?.map((r) => (
            <tr key={r.code}>
              <td>{r.title}</td>
              <td><input type="checkbox" checked={r.enabled} onChange={(e) => run(async () => { await api(`/organizations/${orgId}/service/routine-jobs/${r.code}`, { method: "PUT", body: { enabled: e.target.checked, interval_minutes: r.interval_minutes } }); await routines.reload(); })} /></td>
              <td>{r.interval_minutes}</td><td>{fmtDateTime(r.last_run_at)} {r.last_status ?? ""}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <h3>Sarcini de fundal</h3>
      <div className="bar">{kinds.map(([k, l]) => <button key={k} className="b" disabled={busy} onClick={() => run(async () => { await api(`/organizations/${orgId}/service/jobs`, { method: "POST", body: { kind: k } }); await jobs.reload(); return `${l}: terminat.`; })}>{l}</button>)}</div>
      <table className="grid">
        <thead><tr><th>Sarcina</th><th>Stare</th><th>Rezultat</th><th>Data</th></tr></thead>
        <tbody>{jobs.data?.map((j) => <tr key={j.id}><td>{j.title}</td><td>{j.status}</td><td>{j.error ?? JSON.stringify(j.result)}</td><td>{fmtDateTime(j.created_at)}</td></tr>)}</tbody>
      </table>
    </>
  );
}

interface ActiveU { id: string; user_name: string; email: string; started_at: string; last_seen_at: string; ip_address: string | null; screen: string | null; is_me: boolean }
function Active({ admin }: { admin: boolean }) {
  const { orgId } = useShell();
  const { data, reload, error: e0 } = useOrgApi<ActiveU[]>("/service/active-users");
  const { error, run } = useAction();
  useEffect(() => { const t = setInterval(reload, 30000); return () => clearInterval(t); }, [reload]);
  return (
    <>
      <Messages error={error ?? e0} info={null} />
      <table className="grid">
        <thead><tr><th>Utilizator</th><th>De la</th><th>Ultima activitate</th><th>IP</th><th>Ecran</th><th /></tr></thead>
        <tbody>
          {data?.map((a) => (
            <tr key={a.id}>
              <td>{a.user_name} ({a.email}){a.is_me ? " — dvs." : ""}</td><td>{fmtDateTime(a.started_at)}</td><td>{fmtDateTime(a.last_seen_at)}</td><td>{a.ip_address}</td><td>{a.screen}</td>
              <td>{admin && !a.is_me && <button className="link" onClick={() => run(async () => { await api(`/organizations/${orgId}/service/active-users/${a.id}/terminate`, { method: "POST" }); await reload(); })}>Încheie sesiunea</button>}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </>
  );
}

function Lock({ admin }: { admin: boolean }) {
  const { orgId } = useShell();
  const { data, reload, error: e0 } = useOrgApi<{ is_locked: boolean; message: string | null }>("/service/lock");
  const [msg, setMsg] = useState("Mentenanță programată");
  const { error, info, run } = useAction();
  const set = (is_locked: boolean) => run(async () => { await api(`/organizations/${orgId}/service/lock`, { method: "PUT", body: { is_locked, message: msg } }); await reload(); return is_locked ? "Activitatea utilizatorilor este blocată." : "Activitatea a fost deblocată."; });
  return (
    <>
      <Messages error={error ?? e0} info={info} />
      <p>Stare: <b>{data?.is_locked ? "BLOCATĂ" : "activă"}</b>. Doar administratorii pot lucra cât timp activitatea e blocată.</p>
      {admin ? (
        <div className="bar">
          <Field label="Mesaj pentru utilizatori"><input value={msg} onChange={(e) => setMsg(e.target.value)} /></Field>
          <button className="b primary" onClick={() => set(true)}>Blochează</button>
          <button className="b" onClick={() => set(false)}>Deblochează</button>
        </div>
      ) : (
        <p className="hint">Doar administratorul poate bloca activitatea.</p>
      )}
    </>
  );
}

function Convolution({ admin }: { admin: boolean }) {
  const { orgId } = useShell();
  const [upTo, setUpTo] = useState(`${new Date().getFullYear() - 1}-12-31`);
  const [plan, setPlan] = useState<{ blockers: string[]; entry_lines: number; balances: number | null; history: { closed_up_to: string }[] } | null>(null);
  const [conf, setConf] = useState("");
  const { busy, error, info, run } = useAction();
  if (!admin) return <p className="hint">Convoluția bazei este rezervată administratorului.</p>;
  return (
    <>
      <Messages error={error} info={info} />
      <p className="hint">Închide definitiv anii până la data aleasă: se creează o copie de siguranță, soldurile se reportează într-un document „CONVOLUȚIE”, înregistrările vechi se șterg, iar modificarea datelor se interzice până la acea dată. Operațiunea nu se anulează (doar prin restabilire din copie).</p>
      <div className="bar">
        <input type="date" value={upTo} onChange={(e) => setUpTo(e.target.value)} aria-label="Până la" />
        <button className="b" disabled={busy} onClick={() => run(async () => { setPlan(await api(`/organizations/${orgId}/service/convolution/preview?closed_up_to=${upTo}`)); })}>Analizează</button>
      </div>
      {plan && (
        <>
          {plan.blockers.map((b) => <div key={b} className="error">{b}</div>)}
          {!plan.blockers.length && (
            <>
              <p>Se șterg {plan.entry_lines} înregistrări; se reportează {plan.balances} solduri analitice.</p>
              <div className="bar">
                <input value={conf} onChange={(e) => setConf(e.target.value)} placeholder="IDNO pentru confirmare" />
                <button className="b primary" disabled={busy || !conf} onClick={() => run(async () => { const r = await api<{ backup_id: string }>(`/organizations/${orgId}/service/convolution`, { method: "POST", body: { closed_up_to: upTo, confirm: conf } }); setPlan(null); return `Convoluție efectuată; copie de siguranță: ${r.backup_id}.`; })}>Efectuează convoluția</button>
              </div>
            </>
          )}
          {plan.history.length > 0 && <p className="hint">Convoluții anterioare: {plan.history.map((h) => h.closed_up_to).join(", ")}</p>}
        </>
      )}
    </>
  );
}
