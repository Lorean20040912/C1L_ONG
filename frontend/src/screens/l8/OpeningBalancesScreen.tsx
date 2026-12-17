import { useEffect, useState } from "react";
import { api } from "../../api/client";
import { useCatalogs } from "../../catalog/useCatalogs";
import { useAction } from "../../lib/useAction";
import { ADMIN_ROLES, can, useShell } from "../../shell/tabs";
import { Messages, ReadOnlyNote } from "../admin/Messages";

interface Row { account_id: string; debit: string; credit: string; counterparty_id?: string }
interface Check { total_debit: string; total_credit: string; errors: string[]; warnings: string[]; balanced: boolean }

/** 3.7 Introducerea soldurilor inițiale, cu control (Dt = Kt, tip de cont, cifre de control MF) și înregistrare. */
export function OpeningBalancesScreen() {
  const { orgId, role } = useShell();
  const { catalogs } = useCatalogs(orgId);
  const editable = can(role, ADMIN_ROLES);
  const [date, setDate] = useState(`${new Date().getFullYear()}-01-01`);
  const [rows, setRows] = useState<Row[]>([]);
  const [check, setCheck] = useState<Check | null>(null);
  const [posted, setPosted] = useState(false);
  const { busy, error, info, run } = useAction();
  const base = `/organizations/${orgId}/opening-balance-entry`;

  useEffect(() => {
    api<{ posted: boolean; rows: { account_id: string; debit: number; credit: number; subconto: Record<string, string> | null }[] }>(`${base}?balance_date=${date}`).then((r) => {
      setPosted(r.posted);
      setCheck(null);
      setRows(r.rows.map((x) => ({ account_id: x.account_id, debit: x.debit ? String(x.debit) : "", credit: x.credit ? String(x.credit) : "", counterparty_id: x.subconto?.counterparty_id })));
    });
  }, [base, date]);

  const payload = () => ({
    balance_date: date,
    rows: rows.filter((r) => r.account_id).map((r) => ({ account_id: r.account_id, debit: r.debit || "0", credit: r.credit || "0", subconto: r.counterparty_id ? { counterparty_id: r.counterparty_id } : null })),
  });
  const set = (i: number, patch: Partial<Row>) => setRows(rows.map((r, j) => (j === i ? { ...r, ...patch } : r)));
  const leaf = catalogs.accounts.filter((a) => !a.is_group && !/^[67]/.test(a.code) && a.code !== "000");
  const td = rows.reduce((s, r) => s + Number(r.debit || 0), 0);
  const tk = rows.reduce((s, r) => s + Number(r.credit || 0), 0);

  return (
    <>
      <h1>Solduri inițiale</h1>
      <ReadOnlyNote show={!editable} what="soldurile le introduce contabilul-șef" />
      <Messages error={error} info={info} />
      <div className="bar">
        <label>Data soldurilor <input type="date" value={date} onChange={(e) => setDate(e.target.value)} /></label>
        {posted && <b>✔ înregistrate</b>}
      </div>
      <table className="grid">
        <thead><tr><th>Cont</th><th>Contrapartidă</th><th>Debit</th><th>Credit</th><th /></tr></thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={i}>
              <td>
                <select disabled={!editable} value={r.account_id} onChange={(e) => set(i, { account_id: e.target.value })}>
                  <option value="">—</option>
                  {leaf.map((a) => <option key={a.id} value={a.id}>{a.code} {a.name}</option>)}
                </select>
              </td>
              <td>
                <select disabled={!editable} value={r.counterparty_id ?? ""} onChange={(e) => set(i, { counterparty_id: e.target.value || undefined })}>
                  <option value="">—</option>
                  {catalogs.counterparties.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
                </select>
              </td>
              <td><input disabled={!editable} type="number" min="0" step="0.01" value={r.debit} onChange={(e) => set(i, { debit: e.target.value, credit: e.target.value ? "" : r.credit })} /></td>
              <td><input disabled={!editable} type="number" min="0" step="0.01" value={r.credit} onChange={(e) => set(i, { credit: e.target.value, debit: e.target.value ? "" : r.debit })} /></td>
              <td>{editable && <button className="link" onClick={() => setRows(rows.filter((_, j) => j !== i))}>✕</button>}</td>
            </tr>
          ))}
        </tbody>
        <tfoot>
          <tr><td colSpan={2}><b>Total</b></td><td><b>{td.toFixed(2)}</b></td><td><b>{tk.toFixed(2)}</b></td><td>{td.toFixed(2) === tk.toFixed(2) ? "✔" : "≠"}</td></tr>
        </tfoot>
      </table>
      {editable && (
        <div className="bar">
          <button className="b" onClick={() => setRows([...rows, { account_id: "", debit: "", credit: "" }])}>+ Rând</button>
          <button className="b" disabled={busy} onClick={() => run(async () => { setCheck(await api<Check>(`${base}/check`, { method: "POST", body: payload() })); })}>Verifică</button>
          <button className="b" disabled={busy} onClick={() => run(async () => { await api(base, { method: "PUT", body: payload() }); return "Soldurile au fost salvate (neînregistrate)."; })}>Salvează</button>
          <button className="b primary" disabled={busy} onClick={() => run(async () => { await api(`${base}?post=true`, { method: "PUT", body: payload() }); setPosted(true); return "Soldurile au fost salvate și înregistrate."; })}>Salvează și înregistrează</button>
        </div>
      )}
      {check && (
        <div>
          {check.errors.map((e) => <div key={e} className="error">{e}</div>)}
          {check.warnings.map((w) => <div key={w} className="hint">⚠ {w}</div>)}
          {!check.errors.length && <div className="hint">✔ Controlul a trecut (Dt {check.total_debit} = Kt {check.total_credit}).</div>}
        </div>
      )}
    </>
  );
}
