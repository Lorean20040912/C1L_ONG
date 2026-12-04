import { useCallback, useEffect, useState } from "react";
import { api } from "../../api/client";
import { STATUS_LABELS, type StorageConnection, type StoredFile } from "../../api/storage";
import { Checkbox } from "../../components/Checkbox";
import { useAction } from "../../lib/useAction";
import { ADMIN_ROLES, POSTING_ROLES, can, useShell } from "../../shell/tabs";
import { Messages, ReadOnlyNote } from "./Messages";

interface Form {
  provider: "local" | "google_drive";
  name: string;
  root_path: string;
  auth_mode: "service_account" | "oauth";
  is_active: boolean;
  refresh_token: string;
}

/** Administrare → Setări → Stocare externă: unde se păstrează originalele documentelor (Google Drive sau folder) și starea încărcărilor. */
export function StorageScreen() {
  const { orgId, role } = useShell();
  const base = `/organizations/${orgId}/storage`;
  const [conn, setConn] = useState<StorageConnection | null>(null);
  const [files, setFiles] = useState<StoredFile[]>([]);
  const [filter, setFilter] = useState("");
  const [form, setForm] = useState<Form>({ provider: "google_drive", name: "Stocare originale", root_path: "", auth_mode: "service_account", is_active: true, refresh_token: "" });
  const { busy, error, info, run } = useAction();
  const admin = can(role, ADMIN_ROLES);
  const posting = can(role, POSTING_ROLES);

  const load = useCallback(async () => {
    const c = await api<StorageConnection>(`${base}/connection`);
    setConn(c);
    if (c.configured && c.provider)
      setForm((f) => ({ ...f, provider: c.provider!, name: c.name ?? f.name, root_path: c.root_path ?? "", auth_mode: c.auth_mode ?? "service_account", is_active: c.is_active, refresh_token: "" }));
    setFiles(await api<StoredFile[]>(`${base}/files${filter ? `?status_filter=${filter}` : ""}`));
  }, [base, filter]);
  useEffect(() => {
    load().catch(() => setConn(null));
  }, [load]);

  const act = (path: string, msg: (r: Record<string, number>) => string) =>
    run(async () => {
      const r = await api<Record<string, number>>(`${base}/${path}`, { method: "POST" });
      await load();
      return msg(r);
    });
  const save = () =>
    run(async () => {
      const body = { ...form, root_path: form.root_path || null, auth_mode: form.provider === "google_drive" ? form.auth_mode : null, refresh_token: form.refresh_token || null };
      setConn(await api<StorageConnection>(`${base}/connection`, { method: "PUT", body }));
      await load();
      return "Setările de stocare au fost salvate. Verificați conexiunea.";
    });
  const check = () =>
    run(async () => {
      const c = await api<StorageConnection>(`${base}/connection/check`, { method: "POST" });
      setConn(c);
      return c.last_check_ok ? (c.last_check_message ?? "Conexiunea funcționează.") : undefined;
    });
  const retry = (f: StoredFile) =>
    run(async () => {
      await api(`${base}/files/${f.id}/retry`, { method: "POST" });
      await load();
      return "Fișierul a fost pus din nou la încărcare.";
    });

  const drive = form.provider === "google_drive";
  return (
    <>
      <h1>Stocare externă a originalelor</h1>
      <ReadOnlyNote show={!admin} what="configurarea o face contabilul-șef sau administratorul" />
      <Messages error={error ?? (conn?.last_check_ok === false ? (conn.last_check_message ?? null) : null)} info={info} />
      <div className="hint">
        Originalele (scanuri, facturi, ordine de plată, extrase) se păstrează în stocarea externă, sortate pe
        <b> organizație / grant / linie de buget / an-lună</b>. Încărcarea se face în fundal, cu reîncercări; la schimbarea grantului sau a liniei fișierul se mută singur.
        Cheile Google se pun doar pe server (variabile de mediu), niciodată în aplicație sau în depozit.
      </div>
      {conn && (
        <div className="hint">
          Pe server: folder local {conn.env.local_available ? "disponibil" : "indisponibil (STORAGE_LOCAL_ROOT)"} · cont de serviciu Google{" "}
          {conn.env.service_account_configured ? "configurat" : "neconfigurat"} · client OAuth {conn.env.oauth_client_configured ? "configurat" : "neconfigurat"}.
        </div>
      )}
      {admin && (
        <div className="form">
          <label htmlFor="st-provider">Furnizor</label>
          <select id="st-provider" value={form.provider} onChange={(e) => setForm({ ...form, provider: e.target.value as Form["provider"] })}>
            <option value="google_drive">Google Drive</option>
            <option value="local">Folder pe server</option>
          </select>
          <label htmlFor="st-name">Denumire</label>
          <input id="st-name" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
          {drive && (
            <>
              <label htmlFor="st-auth">Autentificare</label>
              <select id="st-auth" value={form.auth_mode} onChange={(e) => setForm({ ...form, auth_mode: e.target.value as Form["auth_mode"] })}>
                <option value="service_account">Cont de serviciu (unitate partajată)</option>
                <option value="oauth">OAuth (Drive-ul utilizatorului)</option>
              </select>
            </>
          )}
          <label htmlFor="st-root">{drive ? "ID folder rădăcină Drive" : "Subfolder (opțional)"}</label>
          <input id="st-root" value={form.root_path} onChange={(e) => setForm({ ...form, root_path: e.target.value })} />
          {drive && form.auth_mode === "oauth" && (
            <>
              <button type="button" disabled={busy || !conn?.env.oauth_client_configured} onClick={() => run(async () => { const r = await api<{ url: string }>(`${base}/google/authorize`); window.location.href = r.url; })}>
                {conn?.has_refresh_token ? "Reconectează contul Google" : "Conectează contul Google"}
              </button>
              <label htmlFor="st-token">Refresh token OAuth (opțional, dacă nu folosiți butonul)</label>
              <input id="st-token" type="password" autoComplete="off" placeholder={conn?.has_refresh_token ? "salvat (lăsați gol ca să-l păstrați)" : ""} value={form.refresh_token} onChange={(e) => setForm({ ...form, refresh_token: e.target.value })} />
            </>
          )}
          <Checkbox label="Încărcare activă" checked={form.is_active} onChange={(e) => setForm({ ...form, is_active: e.target.checked })} />
        </div>
      )}
      {drive && form.auth_mode === "service_account" && (
        <div className="hint">Contul de serviciu nu are spațiu propriu în „My Drive”: indicați un folder dintr-o unitate partajată (Shared Drive) la care contul de serviciu este membru.</div>
      )}
      <div className="bar">
        {admin && (
          <>
            <button className="b primary" onClick={save} disabled={busy}>Salvează</button>
            <button className="b" onClick={check} disabled={busy || !conn?.configured}>Verifică conexiunea</button>
            <button className="b" onClick={() => act("backfill", (r) => `${r.queued} scanuri puse la încărcare.`)} disabled={busy || !conn?.configured}>Încarcă documentele existente</button>
            <button className="b" onClick={() => act("resync-paths", (r) => `${r.changed} fișiere de mutat.`)} disabled={busy || !conn?.configured}>Recalculează folderele</button>
          </>
        )}
        {posting && (
          <button className="b" onClick={() => act("retry-failed", (r) => `${r.requeued} fișiere puse din nou la încărcare.`)} disabled={busy || !conn?.counts.error}>Reîncearcă erorile</button>
        )}
        <span className="sp" />
        <span>
          În așteptare: {conn?.counts.pending ?? 0} · încărcate: {conn?.counts.uploaded ?? 0} · cu eroare: {conn?.counts.error ?? 0}
        </span>
        <select aria-label="Filtru stare" value={filter} onChange={(e) => setFilter(e.target.value)}>
          <option value="">toate</option>
          <option value="pending">în așteptare</option>
          <option value="uploaded">încărcate</option>
          <option value="error">cu eroare</option>
        </select>
        <button className="b" onClick={() => load()}>Actualizează</button>
      </div>
      <table className="grid">
        <thead>
          <tr>
            <th>Fișier</th>
            <th>Stare</th>
            <th>Locul în stocare</th>
            <th>Încercări</th>
            <th>Eroare</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {files.map((f) => (
            <tr key={f.id}>
              <td>{f.file_name}</td>
              <td>{STATUS_LABELS[f.status]}</td>
              <td>{f.remote_path ?? <span className="muted">{f.desired_path}</span>}</td>
              <td>{f.attempts}</td>
              <td>{f.last_error}</td>
              <td>{posting && f.status !== "uploaded" && <button className="b" onClick={() => retry(f)} disabled={busy}>Reîncearcă</button>}</td>
            </tr>
          ))}
          {files.length === 0 && (
            <tr>
              <td colSpan={6} className="muted">Niciun fișier în stocare.</td>
            </tr>
          )}
        </tbody>
      </table>
    </>
  );
}
