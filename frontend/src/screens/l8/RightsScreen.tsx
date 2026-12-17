import { useState } from "react";
import { api } from "../../api/client";
import { useAction } from "../../lib/useAction";
import { useShell } from "../../shell/tabs";
import { Messages } from "../admin/Messages";
import { Tabs, fmtDateTime, useOrgApi } from "./ui";

interface Catalog { permissions: { code: string; group: string; label: string }[]; roles: string[] }
interface Matrix { roles: Record<string, Record<string, boolean>>; user_overrides: { subject: string; permission: string; allowed: boolean }[] }
interface SUser { user_id: string; full_name: string; email: string; role: string; is_active: boolean; totp_enabled: boolean; last_login_at: string | null; blocked: boolean; block_reason: string | null; online: boolean }
const ROLE_RO: Record<string, string> = { admin: "Administrator", chief_accountant: "Contabil-șef", accountant: "Contabil", project_manager: "Manager proiect", auditor: "Auditor" };

/** 12.3 Utilizatori, roluri și drepturi: matrice pe roluri, blocare, parolă temporară. */
export function RightsScreen() {
  const { orgId, role } = useShell();
  const admin = role === "admin";
  const [tab, setTab] = useState("users");
  const cat = useOrgApi<Catalog>("/rights/catalog");
  const matrix = useOrgApi<Matrix>(admin ? "/rights/matrix" : null);
  const users = useOrgApi<SUser[]>(admin ? "/service/users" : null);
  const { error, info, run } = useAction();
  const base = `/organizations/${orgId}`;
  if (!admin) return <><h1>Utilizatori și drepturi</h1><p className="hint">Administrarea drepturilor este rezervată administratorului.</p></>;
  return (
    <>
      <h1>Utilizatori și drepturi</h1>
      <Messages error={error ?? users.error} info={info} />
      <Tabs tabs={[["users", "Utilizatori"], ["matrix", "Drepturi pe roluri"]]} active={tab} onChange={setTab} />
      {tab === "users" && (
        <table className="grid">
          <thead><tr><th>Utilizator</th><th>Rol</th><th>2FA</th><th>Ultima intrare</th><th>Stare</th><th /></tr></thead>
          <tbody>
            {users.data?.map((u) => (
              <tr key={u.user_id}>
                <td>{u.full_name} <span className="hint">{u.email}</span></td><td>{ROLE_RO[u.role] ?? u.role}</td><td>{u.totp_enabled ? "da" : "—"}</td><td>{fmtDateTime(u.last_login_at)}</td>
                <td>{u.blocked ? `blocat (${u.block_reason ?? "—"})` : u.online ? "online" : "activ"}</td>
                <td>
                  {u.blocked ? (
                    <button className="link" onClick={() => run(async () => { await api(`${base}/service/users/${u.user_id}/unblock`, { method: "POST" }); await users.reload(); })}>Deblochează</button>
                  ) : (
                    <button className="link" onClick={() => { const r = prompt("Motivul blocării"); if (r !== null) run(async () => { await api(`${base}/service/users/${u.user_id}/block`, { method: "POST", body: { reason: r } }); await users.reload(); }); }}>Blochează</button>
                  )}{" "}
                  <button className="link" onClick={() => confirm("Se generează o parolă temporară.") && run(async () => { const r = await api<{ temporary_password: string }>(`${base}/service/users/${u.user_id}/reset-password`, { method: "POST" }); return `Parola temporară (o singură dată): ${r.temporary_password}`; })}>Resetează parola</button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {tab === "matrix" && cat.data && matrix.data && (
        <table className="grid">
          <thead><tr><th>Drept</th>{cat.data.roles.map((r) => <th key={r}>{ROLE_RO[r] ?? r}</th>)}</tr></thead>
          <tbody>
            {cat.data.permissions.map((p) => (
              <tr key={p.code}>
                <td>{p.group} · {p.label}</td>
                {cat.data!.roles.map((r) => (
                  <td key={r} style={{ textAlign: "center" }}>
                    <input type="checkbox" disabled={r === "admin" && ["users.manage", "service.backup"].includes(p.code)} checked={!!matrix.data!.roles[r]?.[p.code]}
                      onChange={(e) => run(async () => { await api(`${base}/rights`, { method: "PUT", body: { subject_kind: "role", subject: r, permission: p.code, allowed: e.target.checked } }); await matrix.reload(); })} />
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </>
  );
}
