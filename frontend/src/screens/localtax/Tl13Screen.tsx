import { useEffect, useState } from "react";
import { api, downloadFile } from "../../api/client";
import { useAction } from "../../lib/useAction";
import { useShell } from "../../shell/tabs";
import { Note } from "../../components/Note";
import { Messages } from "../admin/Messages";

type Row = { code: string; budget_class: string; name: string; unit: string };

/** Darea de seamă TL13 (taxe locale): sumele pe rânduri se introduc manual (cotele le stabilește primăria); export XML. */
export function Tl13Screen() {
  const { orgId } = useShell();
  const base = `/organizations/${orgId}/local-tax`;
  const [rows, setRows] = useState<Row[]>([]);
  const [amounts, setAmounts] = useState<Record<string, string>>({});
  const [f, setF] = useState({ year: new Date().getFullYear(), semester: 1, cuatm: "", cuatm_title: "", fisc: "", fisc_title: "", director: "", accountant: "", caem: "" });
  const { busy, error, run } = useAction();
  useEffect(() => { api<Row[]>(`${base}/tl13/rows`).then(setRows).catch(() => undefined); }, [base]);
  // antetul se completează din „Date despre organizație”; se poate corecta
  useEffect(() => {
    api<Record<string, string | null>>(`/organizations/${orgId}/info`)
      .then((o) => setF((x) => ({
        ...x,
        cuatm: x.cuatm || o.cuatm || "", fisc: x.fisc || o.sfs_office || "", caem: x.caem || o.caem || "",
        director: x.director || o.director_name || "", accountant: x.accountant || o.chief_accountant_name || "",
      })))
      .catch(() => undefined);
  }, [orgId]);
  const [calc, setCalc] = useState<Record<string, { qty: string; rate: string; fac: string }>>({});
  const c = (code: string) => calc[code] ?? { qty: "", rate: "", fac: "" };
  const upd = (code: string, k: "qty" | "rate" | "fac", v: string) => {
    const n = { ...c(code), [k]: v };
    setCalc({ ...calc, [code]: n });
    if (n.qty !== "" && n.rate !== "") setAmounts({ ...amounts, [code]: Math.max(0, Number(n.qty) * Number(n.rate) - (Number(n.fac) || 0)).toFixed(2) });
  };
  const docLines = Object.entries(calc).filter(([, v]) => v.qty !== "" && v.rate !== "")
    .map(([code, v]) => ({ code, qty: v.qty, rate: v.rate, facilities: v.fac || "0" }));
  const saveDoc = () => run(async () => {
    const d = await api<{ id: string }>(`${base}/fee-docs`, { method: "POST", body: { year: f.year, semester: f.semester, lines: docLines } });
    await api(`${base}/fee-docs/${d.id}/post`, { method: "POST" });
  });
  const total = Object.values(amounts).reduce((s, v) => s + (Number(v) || 0), 0);
  const set = (k: keyof typeof f, v: string | number) => setF({ ...f, [k]: v });
  const text = (k: keyof typeof f, label: string) => (<><label htmlFor={`tl-${k}`}>{label}</label><input id={`tl-${k}`} value={String(f[k])} onChange={(e) => set(k, e.target.value)} /></>);
  return (
    <>
      <h1>
        TL13 — dare de seamă pe taxele locale
        <Note text="Cotele le stabilește primăria (decizia consiliului local). Scrieți baza și cota — suma se calculează; antetul se ia din datele organizației. XML-ul se încarcă în e-Cabinet SFS." />
      </h1>
      <Messages error={error} info={null} />
      <div className="form">
        <label htmlFor="tl-year">Anul</label><input id="tl-year" type="number" value={f.year} onChange={(e) => set("year", Number(e.target.value))} />
        <label htmlFor="tl-sem">Semestrul</label>
        <select id="tl-sem" value={f.semester} onChange={(e) => set("semester", Number(e.target.value))}><option value={1}>I</option><option value={2}>II</option></select>
        {text("cuatm", "Cod CUATM")}{text("cuatm_title", "Denumire localitate (ex. 7163, S.ZAICANI)")}
        {text("fisc", "Cod inspectorat SFS")}{text("fisc_title", "Denumire inspectorat (ex. 279, DDF RISCANI)")}
        {text("caem", "Genul principal de activitate (CAEM)")}{text("director", "Conducătorul")}{text("accountant", "Contabil-șef")}
      </div>
      <table className="grid">
        <thead><tr><th>Nr.</th><th>Clasificare</th><th>Denumirea taxei</th><th>U/M</th><th>Baza (cantitate)</th><th>Cota</th><th>Facilități</th><th>Suma taxei, lei</th></tr></thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={r.code}><td>{i + 1}</td><td>{r.budget_class}</td><td>{r.name}</td><td>{r.unit}</td>
              <td><input aria-label={`Baza ${r.name}`} inputMode="decimal" value={c(r.code).qty} onChange={(e) => upd(r.code, "qty", e.target.value)} /></td>
              <td><input aria-label={`Cota ${r.name}`} inputMode="decimal" value={c(r.code).rate} onChange={(e) => upd(r.code, "rate", e.target.value)} /></td>
              <td><input aria-label={`Facilități ${r.name}`} inputMode="decimal" value={c(r.code).fac} onChange={(e) => upd(r.code, "fac", e.target.value)} /></td>
              <td><input aria-label={r.name} inputMode="decimal" value={amounts[r.code] ?? ""} onChange={(e) => setAmounts({ ...amounts, [r.code]: e.target.value })} /></td></tr>
          ))}
          <tr><th colSpan={7}>Total pe taxele locale</th><th>{total.toFixed(2)}</th></tr>
        </tbody>
      </table>
      <div className="bar" style={{ marginTop: 10 }}>
        <button type="button" className="b primary" disabled={busy} onClick={() => run(() => downloadFile(`${base}/tl13.xml`, `tl13-${f.year}-S${f.semester}.xml`, {
          method: "POST", body: { ...f, amounts: Object.fromEntries(Object.entries(amounts).filter(([, v]) => v !== "")) } }))}>XML (e-Cabinet SFS)</button>
        <button type="button" className="b" disabled={busy || docLines.length === 0} onClick={saveDoc}>Salvează documentul și înregistrează (Dt 713.3 — Kt 534.6)</button>
      </div>
    </>
  );
}
