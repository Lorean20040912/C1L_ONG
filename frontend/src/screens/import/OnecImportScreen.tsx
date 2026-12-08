import { useCallback, useEffect, useState } from "react";
import { api } from "../../api/client";
import { useAction } from "../../lib/useAction";
import { day, money } from "../../lib/format";
import { ADMIN_ROLES, can, useShell } from "../../shell/tabs";
import { Messages, ReadOnlyNote } from "../admin/Messages";
import { OnecMonthly } from "./OnecMonthly";

interface Difference {
  account_code: string;
  onec: string;
  app: string;
  difference: string;
}
interface Reconciliation {
  date: string;
  accounts: number;
  matched: number;
  differences: Difference[];
  ok: boolean;
}
interface Run {
  id: string;
  status: string | null;
  stats: Record<string, Record<string, number | string>> | null;
  reconciliation: Reconciliation | null;
  started_at: string | null;
}
interface OpeningBalance {
  account_code: string;
  account_name: string;
  balance_date: string;
  debit: string;
  credit: string;
}

interface Preview {
  source: string;
  accounts: { total: number; new: number; rows: { code: string; name: string; exists: boolean }[] };
  counterparties: { total: number; new: number };
  balances: { total: number; date: string | null; unknown_accounts: string[]; debit: string; credit: string };
  articles: { total: number; new: number };
  documents: { total: number; amount: string; rows: { number: string; date: string; counterparty: string; amount: string }[] };
  errors: string[];
  ok: boolean;
}

/** Fișierul ca base64 (fără prefixul data:), în bucăți, ca să nu depășească stiva la fișiere mari. */
async function toBase64(file: File): Promise<string> {
  const bytes = new Uint8Array(await file.arrayBuffer());
  let bin = "";
  for (let i = 0; i < bytes.length; i += 0x8000) bin += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(bin);
}

const STATUS: Record<string, string> = { pending: "în așteptare", running: "în lucru", done: "terminat", failed: "eșuat" };

/** Migrarea din 1C: încărcarea exportului XML, istoricul rulărilor, soldurile inițiale și reconcilierea balanței. */
export function OnecImportScreen() {
  const { orgId, role } = useShell();
  const [runs, setRuns] = useState<Run[]>([]);
  const [balances, setBalances] = useState<OpeningBalance[]>([]);
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [accountMap, setAccountMap] = useState<Record<string, string>>({});
  const [balanceDate, setBalanceDate] = useState("");
  const [skipErrors, setSkipErrors] = useState(false);
  const { busy, error, info, run } = useAction();
  const allowed = can(role, ADMIN_ROLES);
  const base = `/organizations/${orgId}/onec-import`;

  const load = useCallback(async () => {
    setRuns(await api<Run[]>(`${base}/runs`).catch(() => []));
    setBalances(await api<OpeningBalance[]>(`${base}/opening-balances`).catch(() => []));
  }, [base]);
  useEffect(() => {
    load();
  }, [load]);

  async function payload() {
    if (!file) throw new Error("Alegeți fișierul exportat din 1C (.xml, .csv sau .xlsx)");
    const map = Object.fromEntries(Object.entries(accountMap).filter(([, v]) => v.trim()));
    return {
      filename: file.name,
      content_base64: await toBase64(file),
      account_map: map,
      balance_date: balanceDate || null,
      skip_errors: skipErrors,
    };
  }

  const doPreview = () =>
    run(async () => {
      setPreview(await api<Preview>(`${base}/preview`, { method: "POST", body: await payload() }));
      return "Previzualizare gata: nu s-a scris nimic în baza de date.";
    });

  const upload = () =>
    run(async () => {
      const res = await api<Run>(`${base}/runs/file`, { method: "POST", body: await payload() }).finally(load);
      setPreview(null);
      const rec = res.reconciliation;
      return rec
        ? rec.ok
          ? `Import terminat. Reconciliere: toate cele ${rec.accounts} conturi coincid la ${day(rec.date)}.`
          : `Import terminat. Reconciliere: ${rec.differences.length} conturi cu diferențe.`
        : "Import terminat.";
    });

  const last = runs.find((r) => r.reconciliation)?.reconciliation;

  return (
    <>
      <h1>Import din 1C</h1>
      <Messages error={error} info={info} />
      <ReadOnlyNote show={!allowed} what="importul este permis administratorului și contabilului-șef" />
      {allowed && (
        <div className="form">
          <label htmlFor="o-file">Fișier de export 1C</label>
          <input
            id="o-file"
            type="file"
            accept=".xml,.csv,.txt,.xlsx,.dt,.1cd"
            onChange={(e) => (setFile(e.target.files?.[0] ?? null), setPreview(null))}
          />
          <label htmlFor="o-date">Data soldurilor (dacă lipsește din fișier)</label>
          <input id="o-date" type="date" value={balanceDate} onChange={(e) => (setBalanceDate(e.target.value), setPreview(null))} />
          <div className="bar">
            <button className="b" disabled={busy || !file} onClick={doPreview}>
              Previzualizează
            </button>
            <button className="b primary" disabled={busy || !file || !preview || (preview.errors.length > 0 && !skipErrors)} onClick={upload}>
              Importă
            </button>
          </div>
          <div className="hint">
            Formate: XML ContaHub (<code>&lt;Export&gt;</code>), XML de obiecte 1C, CSV (cu secțiuni <code>[conturi]</code>, <code>[contrapartide]</code>,{" "}
            <code>[solduri]</code>, <code>[articole]</code>, <code>[documente]</code>) și Excel (o foaie pe secțiune). Copiile binare .dt / .1CD trebuie
            exportate mai întâi din 1C. Repetarea importului nu creează dubluri.
          </div>
        </div>
      )}

      {preview && (
        <>
          <h2>Previzualizare ({preview.source})</h2>
          <table className="grid">
            <tbody>
              <tr><td>Conturi</td><td>{preview.accounts.total} ({preview.accounts.new} noi)</td></tr>
              <tr><td>Contrapartide</td><td>{preview.counterparties.total} ({preview.counterparties.new} noi)</td></tr>
              <tr><td>Solduri inițiale</td><td>{preview.balances.total}{preview.balances.date ? ` la ${day(preview.balances.date)}` : ""} · Dt {money(preview.balances.debit)} / Kt {money(preview.balances.credit)}</td></tr>
              <tr><td>Articole de cheltuieli</td><td>{preview.articles.total} ({preview.articles.new} noi)</td></tr>
              <tr><td>Facturi primite (ciorne)</td><td>{preview.documents.total} · {money(preview.documents.amount)} lei</td></tr>
            </tbody>
          </table>
          {preview.balances.unknown_accounts.length > 0 && (
            <>
              <h3>Mapare conturi necunoscute</h3>
              <div className="hint">Conturile din solduri care nu există în ContaHub: indicați contul corespunzător, apoi previzualizați din nou.</div>
              {preview.balances.unknown_accounts.map((c) => (
                <div key={c} className="pair">
                  <span>{c} →</span>
                  <input aria-label={`Contul ContaHub pentru ${c}`} value={accountMap[c] ?? ""} onChange={(e) => setAccountMap({ ...accountMap, [c]: e.target.value })} />
                </div>
              ))}
              <button className="b" disabled={busy} onClick={doPreview}>Aplică maparea</button>
            </>
          )}
          {preview.errors.length > 0 && (
            <>
              <h3>Raport de erori ({preview.errors.length})</h3>
              <ul className="error">
                {preview.errors.map((er, i) => (
                  <li key={i}>{er}</li>
                ))}
              </ul>
              <label>
                <input type="checkbox" checked={skipErrors} onChange={(e) => setSkipErrors(e.target.checked)} /> Importă doar rândurile valide
              </label>
            </>
          )}
        </>
      )}

      <h2>Reconcilierea balanței</h2>
      {last ? (
        <table className="grid">
          <thead>
            <tr>
              <th>Cont</th>
              <th className="num">1C (Dt−Kt)</th>
              <th className="num">Aplicația</th>
              <th className="num">Diferența</th>
            </tr>
          </thead>
          <tbody>
            {last.differences.map((d) => (
              <tr key={d.account_code}>
                <td>{d.account_code}</td>
                <td className="num">{money(d.onec)}</td>
                <td className="num">{money(d.app)}</td>
                <td className="num">{money(d.difference)}</td>
              </tr>
            ))}
            {last.differences.length === 0 && (
              <tr>
                <td colSpan={4}>
                  Balanța coincide pe toate cele {last.accounts} conturi la {day(last.date)}.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      ) : (
        <div className="muted">Nicio reconciliere încă.</div>
      )}

      <h2>Soldurile inițiale importate</h2>
      <table className="grid">
        <thead>
          <tr>
            <th>Data</th>
            <th>Cont</th>
            <th>Denumire</th>
            <th className="num">Debit</th>
            <th className="num">Credit</th>
          </tr>
        </thead>
        <tbody>
          {balances.map((b, i) => (
            <tr key={i}>
              <td>{day(b.balance_date)}</td>
              <td>{b.account_code}</td>
              <td>{b.account_name}</td>
              <td className="num">{money(b.debit)}</td>
              <td className="num">{money(b.credit)}</td>
            </tr>
          ))}
          {balances.length === 0 && (
            <tr>
              <td colSpan={5} className="muted">
                Nu sunt solduri importate.
              </td>
            </tr>
          )}
        </tbody>
      </table>

      <h2>Rulările de import</h2>
      <table className="grid">
        <thead>
          <tr>
            <th>Începută</th>
            <th>Stare</th>
            <th>Rezultat</th>
          </tr>
        </thead>
        <tbody>
          {runs.map((r) => (
            <tr key={r.id}>
              <td>{day(r.started_at)}</td>
              <td>{STATUS[r.status ?? ""] ?? r.status}</td>
              <td>
                {r.stats?.error
                  ? String(r.stats.error)
                  : r.stats
                    ? `conturi noi: ${r.stats.accounts?.created ?? 0}, contrapartide: ${
                        Number(r.stats.counterparties?.created ?? 0) + Number(r.stats.counterparties?.updated ?? 0)
                      }, solduri: ${r.stats.opening_balances?.rows ?? 0}`
                    : ""}
              </td>
            </tr>
          ))}
          {runs.length === 0 && (
            <tr>
              <td colSpan={3} className="muted">
                Nu au fost importuri.
              </td>
            </tr>
          )}
        </tbody>
      </table>
      {can(role, ADMIN_ROLES) && <OnecMonthly />}
    </>
  );
}
