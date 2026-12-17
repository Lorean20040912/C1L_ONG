import { useState } from "react";
import { api } from "../../api/client";
import { money, parseAmount, today } from "../../lib/format";
import { useShell } from "../../shell/tabs";

interface Res {
  gross: string;
  cnas: string;
  cnam: string;
  exemptions: string;
  taxable: string;
  income_tax: string;
  net: string;
  total: string;
  rates: Record<string, string>;
  it_park: boolean;
}

/** Calculator brut – net – total: oricare din cele trei sume dă celelalte (o lună, fără cumul anual). */
export function SalaryCalculator() {
  const { orgId } = useShell();
  const [v, setV] = useState({ net: "", gross: "", total: "" });
  const [opt, setOpt] = useState({ date: today(), personal: true, major: false, dependents: "0" });
  const [res, setRes] = useState<Res | null>(null);
  const [err, setErr] = useState<string | null>(null);

  async function calc() {
    const basis = v.total.trim() ? "total" : v.gross.trim() ? "gross" : "net";
    const amount = parseAmount(v[basis]);
    if (!amount) return setErr("Indicați una din cele trei sume");
    const q = new URLSearchParams({ amount: String(amount), basis, on_date: opt.date, personal: String(opt.personal), major: String(opt.major), dependents: opt.dependents || "0" });
    try {
      setErr(null);
      const r = await api<Res>(`/organizations/${orgId}/salary-calculator?${q}`);
      setRes(r);
      setV({ net: r.net, gross: r.gross, total: r.total });
    } catch (e) {
      setErr((e as Error).message);
    }
  }
  const field = (k: "net" | "gross" | "total", label: string) => (
    <>
      <label htmlFor={`sc-${k}`}>{label}</label>
      <input id={`sc-${k}`} className="num" inputMode="decimal" value={v[k]}
        onChange={(e) => setV({ net: "", gross: "", total: "", [k]: e.target.value })} />
    </>
  );

  return (
    <>
      <h1>Calculator salarii brut – net – total</h1>
      <p className="muted">Indicați UNA din sume. Salariul total = brut + CNAS angajator (fondul social), cum apare în bugetele de granturi.</p>
      <div className="form">
        {field("net", "Salariul net")}
        {field("gross", "Salariul brut")}
        {field("total", "Salariul total (cu fondul social)")}
        <label htmlFor="sc-date">Data (cotele în vigoare)</label>
        <input id="sc-date" type="date" value={opt.date} onChange={(e) => setOpt({ ...opt, date: e.target.value })} />
        <label htmlFor="sc-p">Scutirea personală</label>
        <input id="sc-p" type="checkbox" checked={opt.personal} onChange={(e) => setOpt({ ...opt, personal: e.target.checked })} />
        <label htmlFor="sc-m">Scutirea majorată</label>
        <input id="sc-m" type="checkbox" checked={opt.major} onChange={(e) => setOpt({ ...opt, major: e.target.checked })} />
        <label htmlFor="sc-d">Persoane întreținute</label>
        <input id="sc-d" type="number" min={0} max={20} value={opt.dependents} onChange={(e) => setOpt({ ...opt, dependents: e.target.value })} />
      </div>
      <div className="bar"><button className="b primary" onClick={calc}>Calculează</button></div>
      {err && <p className="error">{err}</p>}
      {res && (
        <table className="grid" style={{ maxWidth: 520 }}>
          <tbody>
            <tr><td>Salariul brut</td><td className="num">{money(res.gross)}</td></tr>
            <tr><td>CNAM angajat ({res.rates.CNAM}%)</td><td className="num">−{money(res.cnam)}</td></tr>
            <tr><td>Scutiri ale lunii</td><td className="num">{money(res.exemptions)}</td></tr>
            <tr><td>Venit impozabil</td><td className="num">{money(res.taxable)}</td></tr>
            <tr><td>Impozit pe venit ({res.rates.impozit}%)</td><td className="num">−{money(res.income_tax)}</td></tr>
            <tr><td><b>Salariul net</b></td><td className="num"><b>{money(res.net)}</b></td></tr>
            <tr><td>CNAS angajator ({res.rates.CNAS}%)</td><td className="num">+{money(res.cnas)}</td></tr>
            <tr><td><b>Salariul total (cost angajator)</b></td><td className="num"><b>{money(res.total)}</b></td></tr>
          </tbody>
        </table>
      )}
      {res?.it_park && <p className="muted">Rezident IT Park: fără CNAS, CNAM și impozit pe venit (incluse în impozitul unic).</p>}
      <p className="muted">Calcul pe o lună; în statul de plată impozitul se calculează cumulat de la începutul anului, cu plafonul scutirilor.</p>
    </>
  );
}
