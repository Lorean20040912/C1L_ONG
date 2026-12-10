import { useCallback, useEffect, useState } from "react";
import { api, downloadFile } from "../../api/client";
import { Checkbox } from "../../components/Checkbox";
import { day, money } from "../../lib/format";
import { useAction } from "../../lib/useAction";
import { POSTING_ROLES, can, useShell } from "../../shell/tabs";
import { Messages } from "../admin/Messages";

interface Out { id: string; status: string; document_id: string; doc_number: string; doc_date: string; total: string | null; counterparty: string | null }
interface Sale { document_id: string; number: string; doc_date: string; counterparty_name: string | null; gross: string; is_posted: boolean; status: string }

/** e-Factura emisă: facturile emise gata de trimis (XML UBL către SFS), export în lot, registrul trimiterilor. */
export function EfacturaOutbox() {
  const { orgId, role } = useShell();
  const base = `/organizations/${orgId}/efactura`;
  const editable = can(role, POSTING_ROLES);
  const { busy, error, info, run, setError } = useAction();
  const [out, setOut] = useState<Out[]>([]);
  const [sales, setSales] = useState<Sale[]>([]);
  const [sel, setSel] = useState<Set<string>>(new Set());
  const load = useCallback(() => {
    api<Out[]>(`${base}/outbox`).then(setOut).catch((e: Error) => setError(e.message));
    api<Sale[]>(`/organizations/${orgId}/sales/invoices`).then(setSales).catch(() => undefined);
  }, [base, orgId, setError]);
  useEffect(load, [load]);
  const toggle = (id: string) => setSel((s) => { const n = new Set(s); if (n.has(id)) n.delete(id); else n.add(id); return n; });
  const exportOne = (id: string) => run(async () => { await api(`${base}/sales/${id}/export`, { method: "POST" }); load(); return "XML-ul a fost generat."; });
  const batch = () =>
    run(async () => {
      const token = [...sel];
      await downloadFile(`${base}/sales/export-batch`, "e-factura.zip", { method: "POST", body: { document_ids: token } });
      load();
    });
  const setStatus = (id: string, status: string) => run(async () => { await api(`${base}/messages/${id}/status`, { method: "PUT", body: { status } }); load(); });
  const NEXT: Record<string, string[]> = { draft: ["sent"], sent: ["signed", "accepted", "rejected"], signed: ["accepted", "rejected"], rejected: [] };

  return (
    <>
      <h1>e-Factura emise</h1>
      <Messages error={error} info={info} />
      <section>
        <h2>Facturi emise</h2>
        <table className="grid">
          <thead><tr><th /><th>Nr.</th><th>Data</th><th>Client</th><th className="num">Total</th><th /></tr></thead>
          <tbody>
            {sales.filter((s) => s.is_posted && s.status === "active").map((s) => (
              <tr key={s.document_id}>
                <td><Checkbox label="" checked={sel.has(s.document_id)} onChange={() => toggle(s.document_id)} /></td>
                <td>{s.number}</td><td>{day(s.doc_date)}</td><td>{s.counterparty_name}</td><td className="num">{money(s.gross)}</td>
                <td>{editable && <button className="b" onClick={() => exportOne(s.document_id)} disabled={busy}>Generează XML</button>}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {editable && <div className="bar"><button className="b primary" onClick={batch} disabled={busy || sel.size === 0}>Export în lot (ZIP)</button></div>}
      </section>
      <section>
        <h2>Registrul e-Facturilor trimise</h2>
        <table className="grid">
          <thead><tr><th>Nr.</th><th>Data</th><th>Client</th><th className="num">Total</th><th>Statut</th><th /></tr></thead>
          <tbody>
            {out.map((m) => (
              <tr key={m.id}>
                <td>{m.doc_number}</td><td>{day(m.doc_date)}</td><td>{m.counterparty}</td><td className="num">{money(m.total)}</td><td>{m.status}</td>
                <td>
                  <button className="b" onClick={() => downloadFile(`${base}/messages/${m.id}/xml`, `${m.doc_number}.xml`)}>XML</button>
                  {editable && (NEXT[m.status] ?? []).map((n) => <button key={n} className="b" onClick={() => setStatus(m.id, n)} disabled={busy}>→ {n}</button>)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
    </>
  );
}
