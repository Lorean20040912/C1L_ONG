import { useState } from "react";
import { api } from "../../api/client";
import { refreshCatalogs } from "../../catalog/useCatalogs";
import { useAction } from "../../lib/useAction";
import { ADMIN_ROLES, can, useShell } from "../../shell/tabs";
import { useIsNgo } from "../../lib/useIsNgo";
import { Messages } from "../admin/Messages";
import { Tabs, useListFilter, useOrgApi } from "./ui";

interface Acc {
  id: string; code: string; name: string; parent_id: string | null; kind_short: string; is_group: boolean; is_currency: boolean;
  is_official: boolean; analytics: { position: number; subconto_type: string; is_required: boolean }[]; children: number; movements: number; deletable: boolean;
}
const SUBCONTO = ["counterparty", "contract", "person", "item", "fixed_asset", "bank_account", "grant", "budget_line", "financing_source"];
const SUBCONTO_RO: Record<string, string> = { counterparty: "Contrapartidă", contract: "Contract", person: "Persoană", item: "Articol", fixed_asset: "Mijloc fix", bank_account: "Cont bancar", grant: "Proiect", budget_line: "Linie buget", financing_source: "Sursă finanțare" };

const CLASSES: Record<string, string> = {
  "1": "Clasa 1. Active imobilizate",
  "2": "Clasa 2. Active circulante",
  "3": "Clasa 3. Capital propriu",
  "4": "Clasa 4. Datorii pe termen lung",
  "5": "Clasa 5. Datorii curente",
  "6": "Clasa 6. Venituri",
  "7": "Clasa 7. Cheltuieli",
  "8": "Clasa 8. Conturi de gestiune",
  "9": "Clasa 9. Conturi extrabilanțiere",
};

/** 3.5 Planul de conturi: vizualizare, extindere (subconturi, analitică) fără a încălca Ordinul MF 119/2013. */
export function ChartScreen() {
  const { orgId, role } = useShell();
  const ngo = useIsNgo(orgId);
  const editable = can(role, ADMIN_ROLES);
  const { data, reload, error: loadError } = useOrgApi<Acc[]>("/chart/accounts");
  const [tab, setTab] = useState("plan");
  const [sel, setSel] = useState<Acc | null>(null);
  const [code, setCode] = useState("");
  const [name, setName] = useState("");
  const [onlyExt, setOnlyExt] = useState(false);
  const [newSub, setNewSub] = useState("");
  const comp = useOrgApi<{ official_count: number; missing_or_changed: { code: string; problem: string; detail: string }[]; extra_synthetic: string[]; ok: boolean }>(tab === "conformity" ? "/chart/compliance" : null);
  const { busy, error, info, run } = useAction();
  const { filtered, input } = useListFilter((data ?? []).filter((a) => !onlyExt || !a.is_official), (a) => `${a.code} ${a.name}`);
  const base = `/organizations/${orgId}/chart/accounts`;
  const after = async (msg: string) => {
    await reload();
    refreshCatalogs(orgId);
    return msg;
  };
  const cur = sel ? data?.find((a) => a.id === sel.id) ?? null : null;
  const setAnalytics = (items: { subconto_type: string; is_required: boolean }[]) =>
    run(async () => {
      await api(`${base}/${cur!.id}/analytics`, { method: "PUT", body: items });
      return after("Analitica a fost salvată.");
    });

  return (
    <>
      <h1>Planul de conturi</h1>
      <p className="hint">Planul respectă Ordinul MF 119/2013: conturile oficiale nu se redenumesc și nu se șterg; se pot adăuga subconturi analitice și subconto-uri.</p>
      <Messages error={error ?? loadError} info={info} />
      <Tabs tabs={[["plan", "Plan"], ["conformity", "Conformitate"]]} active={tab} onChange={setTab} />
      {tab === "conformity" && (
        <>
          {comp.data && (
            <>
              <p>{comp.data.ok ? "✔ Planul conține toate conturile oficiale din șabloane." : "Neconformități:"} ({comp.data.official_count} conturi oficiale în șabloane)</p>
              <ul>{comp.data.missing_or_changed.map((i) => <li key={i.code}>{i.code} — {i.problem}: {i.detail}</li>)}</ul>
              {comp.data.extra_synthetic.length > 0 && <p className="hint">Conturi sintetice în afara șabloanelor: {comp.data.extra_synthetic.join(", ")}</p>}
            </>
          )}
        </>
      )}
      {tab === "plan" && (
        <div style={{ display: "flex", gap: 16, alignItems: "flex-start", flexWrap: "wrap" }}>
          <div style={{ flex: "2 1 520px" }}>
            <div className="bar">
              {input}
              <label><input type="checkbox" checked={onlyExt} onChange={(e) => setOnlyExt(e.target.checked)} /> doar extinderile mele</label>
            </div>
            <table className="grid">
              <thead><tr><th>Cod</th><th>Denumire</th><th>Tip</th><th>Oficial</th><th>Analitică</th><th>Mișcări</th></tr></thead>
              <tbody>
                {filtered.flatMap((a, i) => [
                  ...(i === 0 || filtered[i - 1].code[0] !== a.code[0]
                    ? [<tr key={`c${a.code[0]}`}><th colSpan={6} style={{ textAlign: "left" }}>{CLASSES[a.code[0]] ?? `Clasa ${a.code[0]}`}</th></tr>]
                    : []),
                  <tr key={a.id} className={cur?.id === a.id ? "sel" : ""} onClick={() => setSel(a)} style={{ cursor: "pointer" }}>
                    <td style={{ paddingLeft: a.parent_id ? 22 : undefined, fontWeight: a.parent_id ? undefined : 600 }}>{a.code}</td>
                    <td>{a.name}</td>
                    <td>{a.kind_short}</td>
                    <td>{a.is_official ? "✔" : "extindere"}</td>
                    <td>{a.analytics.map((x) => SUBCONTO_RO[x.subconto_type] ?? x.subconto_type).join(", ")}</td>
                    <td>{a.movements || ""}</td>
                  </tr>,
                ])}
              </tbody>
            </table>
          </div>
          <div style={{ flex: "1 1 280px" }}>
            {cur ? (
              <>
                <h3>{cur.code} — {cur.name}</h3>
                <p className="hint">{cur.is_official ? "Cont oficial: denumirea nu se modifică." : "Extindere proprie."}</p>
                <h4>Analitică (subconto)</h4>
                <ul>
                  {cur.analytics.map((x) => (
                    <li key={x.position}>
                      {SUBCONTO_RO[x.subconto_type]} {x.is_required ? "(obligatoriu)" : ""}
                      {editable && !cur.is_official && (
                        <button className="link" onClick={() => setAnalytics(cur.analytics.filter((y) => y.subconto_type !== x.subconto_type))}> elimină</button>
                      )}
                    </li>
                  ))}
                </ul>
                {editable && cur.analytics.length < 3 && (
                  <div className="bar">
                    <select value={newSub} onChange={(e) => setNewSub(e.target.value)} aria-label="Subconto nou">
                      <option value="">Adaugă subconto…</option>
                      {SUBCONTO.filter((s) => (ngo || !["grant", "budget_line", "financing_source"].includes(s)) && !cur.analytics.some((x) => x.subconto_type === s)).map((s) => <option key={s} value={s}>{SUBCONTO_RO[s]}</option>)}
                    </select>
                    <button className="b" disabled={!newSub || busy} onClick={() => setAnalytics([...cur.analytics, { subconto_type: newSub, is_required: false }])}>Adaugă</button>
                  </div>
                )}
                {editable && !cur.is_official && (
                  <>
                    <button className="b" onClick={() => { const n = prompt("Denumirea nouă", cur.name); if (n) run(async () => { await api(`${base}/${cur.id}`, { method: "PATCH", body: { name: n } }); return after("Redenumit."); }); }}>Redenumește</button>{" "}
                    <button className="b" disabled={!cur.deletable} title={cur.deletable ? "" : "Are mișcări sau subconturi"} onClick={() => run(async () => { await api(`${base}/${cur.id}`, { method: "DELETE" }); setSel(null); return after("Contul a fost șters."); })}>Șterge</button>
                  </>
                )}
                {editable && (
                  <>
                    <h4>Subcont nou sub {cur.code}</h4>
                    <div className="bar">
                      <input value={code} onChange={(e) => setCode(e.target.value)} placeholder={`${cur.code}.1`} style={{ width: 90 }} />
                      <input value={name} onChange={(e) => setName(e.target.value)} placeholder="Denumirea" />
                      <button className="b primary" disabled={!code || !name || busy} onClick={() => run(async () => { await api(base, { method: "POST", body: { code: code.trim(), name: name.trim(), parent_id: cur.id } }); setCode(""); setName(""); return after(`Subcontul ${code} a fost adăugat.`); })}>Adaugă</button>
                    </div>
                  </>
                )}
              </>
            ) : (
              <p className="hint">Alegeți un cont din listă: îi vedeți analitica și îi puteți adăuga subconturi proprii (de ex. 2421.1 „Cont curent MAIB” sau 5211.1 pe un furnizor important).</p>
            )}
          </div>
        </div>
      )}
    </>
  );
}
