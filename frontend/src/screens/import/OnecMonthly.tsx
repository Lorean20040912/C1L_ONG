import { useState } from "react";
import { api } from "../../api/client";
import { useShell } from "../../shell/tabs";

interface Month {
  date: string;
  matched: number;
  accounts: number;
  ok: boolean;
  differences: { account_code: string; onec: string; app: string; difference: string }[];
}

/** Trecerea de la 1C: balanțele 1C de la sfârșitul fiecărei luni (până la 24), comparate lună de lună.
 * Rânduri „data;cont;debit;credit”, de ex. „2026-01-31;242;1500.00;0”. */
export function OnecMonthly() {
  const { orgId } = useShell();
  const [text, setText] = useState("");
  const [res, setRes] = useState<{ months: Month[]; first_difference: string | null } | null>(null);
  const [err, setErr] = useState<string | null>(null);

  async function run() {
    const by: Record<string, { account_code: string; debit: string; credit: string }[]> = {};
    for (const raw of text.split(/\r?\n/)) {
      const [d, code, dt, kt] = raw.split(/[;\t]/).map((x) => (x ?? "").trim());
      if (!d || !code || !/^\d{4}-\d{2}-\d{2}$/.test(d)) continue;
      (by[d] ??= []).push({ account_code: code, debit: (dt || "0").replace(",", "."), credit: (kt || "0").replace(",", ".") });
    }
    try {
      setErr(null);
      setRes(await api(`/organizations/${orgId}/onec-import/reconcile-months`, {
        method: "POST",
        body: { months: Object.entries(by).map(([date, rows]) => ({ date, rows })) },
      }));
    } catch (e) {
      setErr((e as Error).message);
    }
  }

  return (
    <section>
      <h2>Comparația lunară cu 1C (12 luni)</h2>
      <p className="muted">Lipiți balanțele 1C la sfârșitul fiecărei luni: „data;cont;debit;credit” pe fiecare rând.</p>
      <textarea aria-label="Balanțele 1C" rows={6} style={{ width: "100%" }} value={text} onChange={(e) => setText(e.target.value)} />
      <div className="bar"><button className="b primary" disabled={!text.trim()} onClick={run}>Compară</button></div>
      {err && <p className="error">{err}</p>}
      {res && (
        <table className="grid">
          <thead><tr><th>Luna</th><th>Conturi</th><th>Coincid</th><th>Diferențe</th></tr></thead>
          <tbody>
            {res.months.map((m) => (
              <tr key={m.date}>
                <td>{m.date}</td>
                <td className="num">{m.accounts}</td>
                <td className="num">{m.matched}</td>
                <td className={m.ok ? "ok" : "late"}>
                  {m.ok ? "—" : m.differences.map((d) => `${d.account_code}: 1C ${d.onec}, aici ${d.app}`).join("; ")}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {res?.first_difference && <p className="late">Prima lună cu diferențe: {res.first_difference}</p>}
    </section>
  );
}
