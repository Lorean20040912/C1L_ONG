import { useState } from "react";
import { api } from "../../api/client";
import { useCatalogs } from "../../catalog/useCatalogs";
import { useOrgApi } from "../l8/ui";

interface Decision {
  id: string;
  document_id: string;
  line_position: number | null;
  who: string;
  account: string;
  previous_account: string | null;
  confidence: string;
  reason: string;
  sampled: boolean;
  doc_number: string | null;
  doc_date: string | null;
  counterparty: string | null;
  description: string | null;
  amount: string | null;
}

interface Rule {
  id: string;
  counterparty: string | null;
  keyword: string | null;
  account: string;
  note: string | null;
  hits: number;
  created_by: string;
  created_at: string | null;
}

const CONF: Record<string, string> = { high: "sigur", medium: "probabil", low: "nesigur" };

/** „De verificat”: deciziile nesigure și eșantionul de ~10%; corectarea învață o regulă pe furnizor. */
export function ReviewScreen() {
  const { data, reload, error, orgId } = useOrgApi<Decision[]>("/autopost/review");
  const rules = useOrgApi<Rule[]>("/autopost/rules");
  const { catalogs } = useCatalogs(orgId);
  const accounts = catalogs.accounts.filter((a) => !a.is_group);
  const [pick, setPick] = useState<Record<string, string>>({});
  const [msg, setMsg] = useState<string | null>(null);
  const base = `/organizations/${orgId}/autopost`;

  async function act(fn: () => Promise<unknown>, ok: string) {
    try {
      await fn();
      setMsg(ok);
      reload();
      rules.reload();
    } catch (e) {
      setMsg((e as Error).message);
    }
  }

  return (
    <>
      <h1>De verificat</h1>
      <p className="muted">Înregistrările propuse automat cu încredere mică și un eșantion de ~10% din cele sigure. Corectarea contului creează o regulă pentru furnizor.</p>
      {(error || msg) && <p className={error ? "error" : "muted"} role="status">{error ?? msg}</p>}
      <table className="grid">
        <thead>
          <tr><th>Document</th><th>Furnizor</th><th>Rând</th><th>Sumă</th><th>Cont</th><th>De ce</th><th /></tr>
        </thead>
        <tbody>
          {(data ?? []).map((d) => (
            <tr key={d.id}>
              <td>{d.doc_number} {d.doc_date}</td>
              <td>{d.counterparty}</td>
              <td>{d.description}</td>
              <td className="num">{d.amount}</td>
              <td>{d.account} <span className="muted">({CONF[d.confidence] ?? d.confidence}{d.sampled ? ", eșantion" : ""})</span></td>
              <td style={{ maxWidth: 320 }}>{d.reason}</td>
              <td>
                <div className="bar">
                  <button className="b" onClick={() => act(() => api(`${base}/decisions/${d.id}/confirm`, { method: "POST" }), "Confirmat.")}>Corect</button>
                  <select aria-label="Alt cont" value={pick[d.id] ?? ""} onChange={(e) => setPick({ ...pick, [d.id]: e.target.value })}>
                    <option value="">alt cont…</option>
                    {accounts.map((a) => <option key={a.id} value={a.id}>{a.code} {a.name}</option>)}
                  </select>
                  <button
                    className="b primary"
                    disabled={!pick[d.id] || d.line_position === null}
                    onClick={() => act(() => api(`${base}/correct`, { method: "POST", body: { document_id: d.document_id, line_position: d.line_position, account_id: pick[d.id] } }), "Corectat; regula a fost reținută.")}
                  >Corectează</button>
                </div>
              </td>
            </tr>
          ))}
          {data && data.length === 0 && <tr><td colSpan={7} className="muted">Nimic de verificat.</td></tr>}
        </tbody>
      </table>

      <h2>Reguli pe furnizori</h2>
      <table className="grid">
        <thead><tr><th>Furnizor</th><th>Cuvânt-cheie</th><th>Cont</th><th>Folosită</th><th>Stabilită de</th><th /></tr></thead>
        <tbody>
          {(rules.data ?? []).map((r) => (
            <tr key={r.id}>
              <td>{r.counterparty}</td>
              <td>{r.keyword ?? "—"}</td>
              <td>{r.account}</td>
              <td className="num">{r.hits}</td>
              <td>{r.created_by} {r.created_at?.slice(0, 10)}</td>
              <td><button className="b" onClick={() => act(() => api(`${base}/rules/${r.id}`, { method: "DELETE" }), "Regula a fost dezactivată.")}>Dezactivează</button></td>
            </tr>
          ))}
        </tbody>
      </table>
    </>
  );
}
