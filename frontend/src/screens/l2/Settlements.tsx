import { useCallback, useEffect, useState } from "react";
import { api } from "../../api/client";
import { useCatalogs } from "../../catalog/useCatalogs";
import { money, today } from "../../lib/format";
import { useAction } from "../../lib/useAction";
import { ADMIN_ROLES, POSTING_ROLES, can, useShell } from "../../shell/tabs";
import { Messages } from "../admin/Messages";

interface BalRow {
  counterparty_id: string;
  counterparty: string | null;
  idno: string | null;
  account_code: string;
  opening: string;
  debit: string;
  credit: string;
  closing: string;
}
interface Meta {
  account_keys: { key: string; label: string; default: string }[];
  settings: Record<string, string>;
}
type Tab = "balances" | "advances" | "reconciliation" | "inventory" | "settings";

/** Decontări cu contrapartide: solduri, avansuri, act de verificare, inventariere, setarea conturilor. */
export function Settlements() {
  const { orgId, role } = useShell();
  const { catalogs } = useCatalogs(orgId);
  const base = `/organizations/${orgId}/l2`;
  const { busy, error, info, run, setError } = useAction();
  const [tab, setTab] = useState<Tab>("balances");
  const [from, setFrom] = useState(`${new Date().getFullYear()}-01-01`);
  const [to, setTo] = useState(today());
  const [cp, setCp] = useState("");
  const [rows, setRows] = useState<BalRow[]>([]);
  const [adv, setAdv] = useState<{ given: BalRow[]; received: BalRow[] } | null>(null);
  const [inv, setInv] = useState<{ rows: { counterparty_id: string; counterparty: string; receivable: string; payable: string }[] } | null>(null);
  const [rec, setRec] = useState<{ lines: BalRow[]; net_balance: string; we_owe: string; they_owe: string } | null>(null);
  const [theirs, setTheirs] = useState("");
  const [meta, setMeta] = useState<Meta | null>(null);
  const [edit, setEdit] = useState<Record<string, string>>({});

  const load = useCallback(() => {
    const q = (p: Promise<unknown>) => p.catch((e: Error) => setError(e.message));
    if (tab === "balances") q(api<{ rows: BalRow[] }>(`${base}/balances?date_from=${from}&date_to=${to}${cp ? `&counterparty_id=${cp}` : ""}`).then((r) => setRows(r.rows)));
    if (tab === "advances") q(api<{ given: BalRow[]; received: BalRow[] }>(`${base}/advances?as_of=${to}`).then(setAdv));
    if (tab === "inventory") q(api<{ rows: never[] }>(`${base}/inventory?as_of=${to}`).then(setInv));
    if (tab === "settings") q(api<Meta>(`${base}/meta`).then((m) => { setMeta(m); setEdit(m.settings); }));
  }, [tab, base, from, to, cp, setError]);
  useEffect(load, [load]);

  const compute = () =>
    run(async () => {
      if (!cp) throw new Error("Alegeți contrapartida");
      setRec(await api(`${base}/reconciliation?counterparty_id=${cp}&date_from=${from}&date_to=${to}`));
    });
  const saveAct = () =>
    run(async () => {
      if (!rec) throw new Error("Calculați mai întâi actul");
      const ours = Number(rec.net_balance);
      const their = Number(theirs.replace(",", ".")) || 0;
      await api(`${base}/docs`, {
        method: "POST",
        body: { kind: "reconciliation_act", doc_date: to, counterparty_id: cp, lines: [],
          payload: { date_from: from, date_to: to, our_balance: String(ours), their_balance: String(their), difference: String(ours - their), status: ours === their ? "confirmed" : "disputed" } },
      });
      return "Actul de verificare a fost salvat.";
    });
  const saveSettings = () =>
    run(async () => {
      await api(`${base}/settings`, { method: "PUT", body: { accounts: edit } });
      load();
      return "Conturile de decontare au fost salvate.";
    });

  const tabs: [Tab, string][] = [["balances", "Solduri"], ["advances", "Avansuri"], ["reconciliation", "Act de verificare"], ["inventory", "Inventariere"], ["settings", "Conturi de decontare"]];
  return (
    <>
      <h1>Decontări cu contrapartide</h1>
      <Messages error={error} info={info} />
      <div className="bar">
        {tabs.map(([k, t]) => (
          <button key={k} className={`b${tab === k ? " primary" : ""}`} onClick={() => setTab(k)}>{t}</button>
        ))}
      </div>
      {tab !== "settings" && (
        <div className="form">
          <label htmlFor="st-from">De la</label>
          <input id="st-from" type="date" value={from} onChange={(e) => setFrom(e.target.value)} />
          <label htmlFor="st-to">Până la</label>
          <input id="st-to" type="date" value={to} onChange={(e) => setTo(e.target.value)} />
          {(tab === "balances" || tab === "reconciliation") && (
            <>
              <label htmlFor="st-cp">Contrapartidă</label>
              <select id="st-cp" value={cp} onChange={(e) => setCp(e.target.value)}>
                <option value="">— toate —</option>
                {catalogs.counterparties.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
              </select>
            </>
          )}
        </div>
      )}
      {tab === "balances" && (
        <table className="grid">
          <thead><tr><th>Contrapartidă</th><th>Cont</th><th className="num">Sold inițial</th><th className="num">Debit</th><th className="num">Credit</th><th className="num">Sold final</th></tr></thead>
          <tbody>
            {rows.map((r, i) => (
              <tr key={i}><td>{r.counterparty}</td><td>{r.account_code}</td><td className="num">{money(r.opening)}</td><td className="num">{money(r.debit)}</td><td className="num">{money(r.credit)}</td><td className="num">{money(r.closing)}</td></tr>
            ))}
            {rows.length === 0 && <tr><td colSpan={6}>Nu există solduri.</td></tr>}
          </tbody>
        </table>
      )}
      {tab === "advances" && adv && (
        <>
          {(["given", "received"] as const).map((k) => (
            <section key={k}>
              <h2>{k === "given" ? "Avansuri acordate (furnizori)" : "Avansuri primite (cumpărători)"}</h2>
              <table className="grid">
                <thead><tr><th>Contrapartidă</th><th>Cont</th><th className="num">Sold</th></tr></thead>
                <tbody>
                  {adv[k].map((r, i) => <tr key={i}><td>{r.counterparty}</td><td>{r.account_code}</td><td className="num">{money(r.closing)}</td></tr>)}
                  {adv[k].length === 0 && <tr><td colSpan={3}>Niciun avans.</td></tr>}
                </tbody>
              </table>
            </section>
          ))}
        </>
      )}
      {tab === "reconciliation" && (
        <section>
          <div className="bar">
            <button className="b primary" onClick={compute} disabled={busy}>Calculează</button>
          </div>
          {rec && (
            <>
              <table className="grid">
                <thead><tr><th>Cont</th><th className="num">Sold inițial</th><th className="num">Debit</th><th className="num">Credit</th><th className="num">Sold final</th></tr></thead>
                <tbody>
                  {rec.lines.map((r, i) => <tr key={i}><td>{r.account_code}</td><td className="num">{money(r.opening)}</td><td className="num">{money(r.debit)}</td><td className="num">{money(r.credit)}</td><td className="num">{money(r.closing)}</td></tr>)}
                </tbody>
              </table>
              <p>Soldul nostru: {money(rec.net_balance)} (ei ne datorează {money(rec.they_owe)}; noi le datorăm {money(rec.we_owe)})</p>
              {can(role, POSTING_ROLES) && (
                <div className="form">
                  <label htmlFor="st-their">Soldul confirmat de partener</label>
                  <input id="st-their" className="num" value={theirs} onChange={(e) => setTheirs(e.target.value)} />
                  <button className="b primary" onClick={saveAct} disabled={busy}>Salvează actul</button>
                </div>
              )}
            </>
          )}
        </section>
      )}
      {tab === "inventory" && inv && (
        <table className="grid">
          <thead><tr><th>Contrapartidă</th><th className="num">Creanțe</th><th className="num">Datorii</th></tr></thead>
          <tbody>
            {inv.rows.map((r) => <tr key={r.counterparty_id}><td>{r.counterparty}</td><td className="num">{money(r.receivable)}</td><td className="num">{money(r.payable)}</td></tr>)}
            {inv.rows.length === 0 && <tr><td colSpan={3}>Nu există decontări deschise.</td></tr>}
          </tbody>
        </table>
      )}
      {tab === "settings" && meta && (
        <section>
          <div className="form">
            {meta.account_keys.map((k) => (
              <div key={k.key} style={{ display: "contents" }}>
                <label htmlFor={`as-${k.key}`}>{k.label}</label>
                <input id={`as-${k.key}`} value={edit[k.key] ?? ""} placeholder={k.default} disabled={!can(role, ADMIN_ROLES)}
                       onChange={(e) => setEdit((s) => ({ ...s, [k.key]: e.target.value }))} />
              </div>
            ))}
          </div>
          {can(role, ADMIN_ROLES) && <div className="bar"><button className="b primary" onClick={saveSettings} disabled={busy}>Salvează</button></div>}
        </section>
      )}
    </>
  );
}
