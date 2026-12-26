import { useState } from "react";
import { api, apiDownload } from "../../api/client";
import { useAction } from "../../lib/useAction";
import { ADMIN_ROLES, can, useShell } from "../../shell/tabs";
import { Messages } from "../admin/Messages";
import { Field, Tabs, fmtDateTime, useListFilter, useOrgApi } from "./ui";

// ───────────── 3.6 Directoare ─────────────
interface Dir { code: string; name: string; count: number; editable: boolean }
interface Item { id: string; code: string; name: string; is_active: boolean }
export function DirectoriesScreen() {
  const { orgId, role } = useShell();
  const editable = can(role, ADMIN_ROLES);
  const dirs = useOrgApi<Dir[]>("/directories");
  const [dir, setDir] = useState("units");
  const items = useOrgApi<Item[]>(`/directories/${dir}/items`);
  const [code, setCode] = useState("");
  const [name, setName] = useState("");
  const { error, info, run } = useAction();
  const { filtered, input } = useListFilter(items.data, (i) => `${i.code} ${i.name}`);
  const cur = dirs.data?.find((d) => d.code === dir);
  return (
    <>
      <h1>Directoare</h1>
      <Messages error={error ?? dirs.error} info={info} />
      <div style={{ display: "flex", gap: 16, flexWrap: "wrap" }}>
        <ul style={{ minWidth: 220 }}>
          {dirs.data?.map((d) => (
            <li key={d.code}>
              <button className={d.code === dir ? "b primary" : "link"} onClick={() => d.editable && setDir(d.code)} disabled={!d.editable} title={d.editable ? "" : "Are ecran propriu în meniu"}>{d.name} ({d.count})</button>
            </li>
          ))}
        </ul>
        <div style={{ flex: 1 }}>
          <h3>{cur?.name}</h3>
          <div className="bar">{input}</div>
          <table className="grid">
            <thead><tr><th>Cod</th><th>Denumire</th></tr></thead>
            <tbody>{filtered.map((i) => <tr key={i.id}><td>{i.code}</td><td>{i.name}</td></tr>)}</tbody>
          </table>
          {editable && (
            <div className="bar">
              <input value={code} onChange={(e) => setCode(e.target.value)} placeholder="Cod" style={{ width: 100 }} />
              <input value={name} onChange={(e) => setName(e.target.value)} placeholder="Denumire" />
              <button className="b" disabled={!code || !name} onClick={() => run(async () => { await api(`/organizations/${orgId}/directories/${dir}/items`, { method: "POST", body: { code, name } }); setCode(""); setName(""); await items.reload(); await dirs.reload(); })}>Adaugă</button>
            </div>
          )}
        </div>
      </div>
    </>
  );
}

// ───────────── 12.6.1 Machete de tipar ─────────────
interface Tpl { id: string; code: string; name: string; doc_type: string; body: string; version: number }
export function PrintTemplatesScreen() {
  const { orgId, role } = useShell();
  const editable = can(role, ADMIN_ROLES);
  const tpls = useOrgApi<Tpl[]>("/print-templates");
  const [sel, setSel] = useState<Tpl | null>(null);
  const [body, setBody] = useState("");
  const [preview, setPreview] = useState("");
  const { error, info, run } = useAction();
  const open = (t: Tpl) => { setSel(t); setBody(t.body); setPreview(""); };
  return (
    <>
      <h1>Machete ale formularelor de tipar</h1>
      <Messages error={error ?? tpls.error} info={info} />
      <p className="hint">Câmpuri: {"{{doc_number}} {{doc_date}} {{total_amount}} {{counterparty.name}} {{org.name}} {{org.director_name}}"}, rânduri: {"{{#lines}}…{{/lines}}"}. Scripturile sunt interzise.</p>
      <div style={{ display: "flex", gap: 16, flexWrap: "wrap" }}>
        <table className="grid" style={{ flex: "1 1 300px" }}>
          <thead><tr><th>Cod</th><th>Denumire</th><th>Tip</th><th>v</th></tr></thead>
          <tbody>{tpls.data?.map((t) => <tr key={t.id} className={sel?.id === t.id ? "sel" : ""} style={{ cursor: "pointer" }} onClick={() => open(t)}><td>{t.code}</td><td>{t.name}</td><td>{t.doc_type}</td><td>{t.version}</td></tr>)}</tbody>
        </table>
        <div style={{ flex: "2 1 420px" }}>
          {sel ? (
            <>
              <textarea value={body} onChange={(e) => setBody(e.target.value)} rows={12} style={{ width: "100%", fontFamily: "monospace" }} readOnly={!editable} aria-label="Macheta HTML" />
              <div className="bar">
                {editable && <button className="b primary" onClick={() => run(async () => { await api(`/organizations/${orgId}/print-templates/${sel.id}`, { method: "PUT", body: { code: sel.code, name: sel.name, doc_type: sel.doc_type, body } }); await tpls.reload(); return "Macheta a fost salvată (versiune nouă)."; })}>Salvează</button>}
                <button className="b" onClick={() => run(async () => { const token = localStorage.getItem("contahub.access"); const r = await fetch(`/api/organizations/${orgId}/print-templates/${sel.id}/render`, { method: "POST", headers: { "Content-Type": "application/json", ...(token ? { Authorization: `Bearer ${token}` } : {}) }, body: JSON.stringify({}) }); setPreview(await r.text()); })}>Previzualizare</button>
              </div>
              {preview && <iframe title="Previzualizare" sandbox="" srcDoc={preview} style={{ width: "100%", height: 260, border: "1px solid var(--border)", background: "#fff" }} />}
            </>
          ) : (
            <p className="hint">Alegeți o machetă.</p>
          )}
        </div>
      </div>
    </>
  );
}

// ───────────── 12.6.3 Variante de rapoarte ─────────────
interface Variant { id: string; report_code: string; name: string; settings: Record<string, unknown>; shared: boolean; mine: boolean }
export function ReportVariantsScreen() {
  const { orgId, role } = useShell();
  const list = useOrgApi<Variant[]>("/report-variants");
  const [report, setReport] = useState("osv");
  const [name, setName] = useState("");
  const [settings, setSettings] = useState("{}");
  const [shared, setShared] = useState(false);
  const { error, info, run } = useAction();
  const { filtered, input } = useListFilter(list.data, (v) => `${v.report_code} ${v.name}`);
  return (
    <>
      <h1>Variante de rapoarte</h1>
      <Messages error={error ?? list.error} info={info} />
      <p className="hint">Variantele se salvează direct din raport (butonul „Salvează varianta”); aici se văd și se șterg.</p>
      <div className="bar">{input}</div>
      <table className="grid">
        <thead><tr><th>Raport</th><th>Varianta</th><th>Tip</th><th /></tr></thead>
        <tbody>
          {filtered.map((v) => (
            <tr key={v.id}>
              <td>{v.report_code}</td><td>{v.name}</td><td>{v.shared ? "comună" : "personală"}</td>
              <td>{(v.mine || can(role, ADMIN_ROLES)) && <button className="link" onClick={() => run(async () => { await api(`/organizations/${orgId}/report-variants/${v.id}`, { method: "DELETE" }); await list.reload(); })}>Șterge</button>}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <details className="add">
        <summary>Variantă introdusă manual (avansat)</summary>
      <div className="bar">
        <input value={report} onChange={(e) => setReport(e.target.value)} placeholder="Cod raport" style={{ width: 120 }} />
        <input value={name} onChange={(e) => setName(e.target.value)} placeholder="Numele variantei" />
        <input value={settings} onChange={(e) => setSettings(e.target.value)} placeholder='Setări JSON, ex. {"prefix":"5"}' />
        {can(role, ADMIN_ROLES) && <label><input type="checkbox" checked={shared} onChange={(e) => setShared(e.target.checked)} /> comună</label>}
        <button className="b" disabled={!name} onClick={() => run(async () => { let s = {}; try { s = JSON.parse(settings); } catch { throw new Error("Setări JSON invalide"); } await api(`/organizations/${orgId}/report-variants`, { method: "POST", body: { report_code: report, name, settings: s, shared } }); setName(""); await list.reload(); })}>Salvează varianta</button>
      </div>
      </details>
    </>
  );
}

// ───────────── 12.7 Setări de sincronizare ─────────────
interface Node { id: string; name: string; kind: string; direction: string; endpoint: string | null; enabled: boolean; last_sync_at: string | null; last_status: string | null }
export function SyncSettingsScreen() {
  const { orgId, role } = useShell();
  const editable = can(role, ADMIN_ROLES);
  const [tab, setTab] = useState("nodes");
  const nodes = useOrgApi<Node[]>(editable ? "/sync-nodes" : null);
  const [name, setName] = useState("");
  const [kind, setKind] = useState("file_exchange");
  const [direction, setDirection] = useState("both");
  const [tables, setTables] = useState("");
  const [logFor, setLogFor] = useState<string | null>(null);
  const log = useOrgApi<{ id: number; direction: string; status: string; message: string | null; created_at: string }[]>(logFor ? `/sync-nodes/${logFor}/log` : null);
  const { error, info, run } = useAction();
  if (!editable) return <><h1>Setări de sincronizare</h1><p className="hint">Rezervat contabilului-șef și administratorului.</p></>;
  return (
    <>
      <h1>Setări de sincronizare a datelor</h1>
      <Messages error={error ?? nodes.error} info={info} />
      <Tabs tabs={[["nodes", "Noduri / planuri de schimb"], ["new", "Nod nou"]]} active={tab} onChange={setTab} />
      {tab === "nodes" && (
        <>
          <table className="grid">
            <thead><tr><th>Nod</th><th>Tip</th><th>Sens</th><th>Ultima sincronizare</th><th /></tr></thead>
            <tbody>
              {nodes.data?.map((n) => (
                <tr key={n.id}>
                  <td>{n.name}</td><td>{n.kind}</td><td>{n.direction}</td><td>{fmtDateTime(n.last_sync_at)} {n.last_status ?? ""}</td>
                  <td>
                    {n.direction !== "receive" && <button className="link" onClick={() => run(async () => { await apiDownload(`/organizations/${orgId}/sync-nodes/${n.id}/export`, `schimb-${n.name}.chb.gz`, "POST"); await nodes.reload(); })}>Export</button>}{" "}
                    <button className="link" onClick={() => setLogFor(n.id)}>Jurnal</button>{" "}
                    <button className="link" onClick={() => run(async () => { await api(`/organizations/${orgId}/sync-nodes/${n.id}`, { method: "DELETE" }); await nodes.reload(); })}>Șterge</button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {logFor && <ul>{log.data?.map((l) => <li key={l.id}>{fmtDateTime(l.created_at)} · {l.direction} · {l.status} {l.message}</li>)}</ul>}
        </>
      )}
      {tab === "new" && (
        <div className="form">
          <Field label="Denumire"><input value={name} onChange={(e) => setName(e.target.value)} /></Field>
          <Field label="Tip"><select value={kind} onChange={(e) => setKind(e.target.value)}><option value="file_exchange">Schimb prin fișier</option><option value="onec">1C</option><option value="api">API extern</option></select></Field>
          <Field label="Sens"><select value={direction} onChange={(e) => setDirection(e.target.value)}><option value="both">ambele</option><option value="send">trimite</option><option value="receive">primește</option></select></Field>
          <Field label="Tabele incluse (separate prin virgulă; gol = toate)"><input value={tables} onChange={(e) => setTables(e.target.value)} placeholder="counterparties, accounts" /></Field>
          <button className="b primary" disabled={!name} onClick={() => run(async () => { await api(`/organizations/${orgId}/sync-nodes`, { method: "POST", body: { name, kind, direction, object_filter: tables.trim() ? { tables: tables.split(",").map((t) => t.trim()).filter(Boolean) } : null } }); setName(""); setTab("nodes"); await nodes.reload(); return "Nodul a fost creat."; })}>Creează</button>
        </div>
      )}
    </>
  );
}
