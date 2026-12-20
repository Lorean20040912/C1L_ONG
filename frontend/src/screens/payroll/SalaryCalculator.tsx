import { Fragment, useEffect, useRef, useState } from "react";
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

type Basis = "net" | "gross" | "total";
type Look = "cards" | "slip" | "line";

const LOOKS: [Look, string][] = [
  ["cards", "A · Trei sume"],
  ["slip", "B · Fluturaș"],
  ["line", "C · Un rând"],
];
const LOOK_KEY = "contahub:salary-calculator-look";

const NOTES = {
  net: "Suma pe care angajatul o primește pe card.",
  gross: "Salariul din contract, înainte de reținerile angajatului (CNAM și impozitul pe venit).",
  total: "Cât costă angajatul pentru firmă: brut + CNAS plătit de angajator. Așa apare și în bugetele de granturi.",
  exemptions: "Scutirea personală (și majorată), plus cea pentru persoanele întreținute, pe o lună.",
  monthly: "Calcul pe o lună. În statul de plată impozitul se calculează cumulat de la începutul anului, cu plafonul scutirilor.",
};

const pct = (x: string | undefined) => `${Number(x ?? 0).toLocaleString("ro-RO", { maximumFractionDigits: 2 })}%`;

/** O notă care nu distrage: un asterisc; explicația apare la trecerea mouse-ului (sau la atingere). */
function Note({ text }: { text: string }) {
  return (
    <sup className="note" title={text} tabIndex={0} aria-label={text} style={{ cursor: "help", color: "#888", marginLeft: 2 }}>
      *
    </sup>
  );
}

/** Calculator brut – net – total (o lună): scrieți oricare sumă, celelalte se calculează singure. */
export function SalaryCalculator() {
  const { orgId } = useShell();
  const [basis, setBasis] = useState<Basis>("gross");
  const [amount, setAmount] = useState("");
  const [opt, setOpt] = useState({ date: today(), personal: true, major: false, dependents: "0" });
  const [res, setRes] = useState<Res | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [showOpts, setShowOpts] = useState(false);
  const [look, setLook] = useState<Look>(() => (localStorage.getItem(LOOK_KEY) as Look) || "cards");
  const seq = useRef(0);

  useEffect(() => localStorage.setItem(LOOK_KEY, look), [look]);

  // calcul automat, la o clipă după ce se oprește scrisul
  useEffect(() => {
    const value = parseAmount(amount);
    if (!value) {
      setRes(null);
      return;
    }
    const id = ++seq.current;
    const t = setTimeout(() => {
      const q = new URLSearchParams({
        amount: String(value),
        basis,
        on_date: opt.date,
        personal: String(opt.personal),
        major: String(opt.major),
        dependents: opt.dependents || "0",
      });
      api<Res>(`/organizations/${orgId}/salary-calculator?${q}`).then(
        (r) => id === seq.current && (setRes(r), setErr(null)),
        (e: Error) => id === seq.current && setErr(e.message),
      );
    }, 350);
    return () => clearTimeout(t);
  }, [orgId, amount, basis, opt]);

  const shown = (k: Basis) => (k === basis ? amount : res ? money(res[k]) : "");
  const edit = (k: Basis, v: string) => {
    setBasis(k);
    setAmount(v);
  };

  const options = (
    <div style={{ marginTop: 8 }}>
      <button className="link" onClick={() => setShowOpts(!showOpts)}>
        {showOpts ? "▾" : "▸"} Scutiri și data
        {!showOpts && <span className="muted"> · {[opt.personal && "personală", opt.major && "majorată", Number(opt.dependents) > 0 && `${opt.dependents} întreținute`].filter(Boolean).join(", ") || "fără scutiri"}</span>}
      </button>
      {showOpts && (
        <div className="form" style={{ marginTop: 6 }}>
          <label htmlFor="sc-p">Scutirea personală</label>
          <input id="sc-p" type="checkbox" checked={opt.personal} onChange={(e) => setOpt({ ...opt, personal: e.target.checked })} />
          <label htmlFor="sc-m">Scutirea majorată</label>
          <input id="sc-m" type="checkbox" checked={opt.major} onChange={(e) => setOpt({ ...opt, major: e.target.checked })} />
          <label htmlFor="sc-d">Persoane întreținute</label>
          <input id="sc-d" type="number" min={0} max={20} value={opt.dependents} onChange={(e) => setOpt({ ...opt, dependents: e.target.value })} />
          <label htmlFor="sc-date">Cotele în vigoare la</label>
          <input id="sc-date" type="date" value={opt.date} onChange={(e) => setOpt({ ...opt, date: e.target.value })} />
        </div>
      )}
    </div>
  );

  const breakdown = res && (
    <table className="grid" style={{ maxWidth: 460 }}>
      <tbody>
        <tr>
          <td>Salariul brut</td>
          <td className="num">{money(res.gross)}</td>
        </tr>
        <tr>
          <td>− CNAM angajat {pct(res.rates.CNAM)}</td>
          <td className="num">{money(res.cnam)}</td>
        </tr>
        <tr>
          <td>
            − Impozit pe venit {pct(res.rates.impozit)}
            <Note text={`Venit impozabil ${money(res.taxable)} = brut − CNAM − scutiri ${money(res.exemptions)}. ${NOTES.exemptions}`} />
          </td>
          <td className="num">{money(res.income_tax)}</td>
        </tr>
        <tr>
          <td>
            <b>= Salariul net</b>
          </td>
          <td className="num">
            <b>{money(res.net)}</b>
          </td>
        </tr>
        <tr>
          <td>+ CNAS angajator {pct(res.rates.CNAS)}</td>
          <td className="num">{money(res.cnas)}</td>
        </tr>
        <tr>
          <td>
            <b>Costul total pentru firmă</b>
          </td>
          <td className="num">
            <b>{money(res.total)}</b>
          </td>
        </tr>
      </tbody>
    </table>
  );

  const big = (k: Basis, label: string) => (
    <div
      key={k}
      style={{
        flex: "1 1 180px",
        border: `2px solid ${basis === k ? "#d4a017" : "#e3e3e3"}`,
        borderRadius: 10,
        padding: "12px 14px",
        background: basis === k ? "#fffbea" : "#fff",
      }}
    >
      <label htmlFor={`sc-${k}`} style={{ display: "block", fontSize: 13, color: "#555" }}>
        {label}
        <Note text={NOTES[k]} />
      </label>
      <input
        id={`sc-${k}`}
        className="num"
        inputMode="decimal"
        value={shown(k)}
        onFocus={(e) => e.target.select()}
        onChange={(e) => edit(k, e.target.value)}
        style={{ fontSize: 24, width: "100%", border: "none", background: "transparent", outline: "none", fontWeight: 600 }}
        placeholder="0,00"
      />
    </div>
  );

  return (
    <>
      <h1 style={{ display: "flex", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
        Calculator salarii
        <span style={{ fontSize: 13, fontWeight: 400 }}>
          {LOOKS.map(([k, t]) => (
            <button key={k} className={`b${look === k ? " primary" : ""}`} style={{ marginRight: 4 }} onClick={() => setLook(k)} title="Alegeți aspectul care vă e mai comod">
              {t}
            </button>
          ))}
        </span>
      </h1>
      <p className="muted">
        Scrieți oricare sumă — celelalte se calculează singure.
        <Note text={NOTES.monthly} />
      </p>

      {look === "cards" && (
        <>
          <div style={{ display: "flex", gap: 12, flexWrap: "wrap", maxWidth: 760 }}>
            {big("net", "Net (pe card)")}
            {big("gross", "Brut (în contract)")}
            {big("total", "Total (cost firmă)")}
          </div>
          {options}
          {res && <div style={{ marginTop: 12 }}>{breakdown}</div>}
        </>
      )}

      {look === "slip" && (
        <div style={{ display: "flex", gap: 24, flexWrap: "wrap", alignItems: "flex-start" }}>
          <div style={{ flex: "0 1 300px" }}>
            <div style={{ display: "grid", gridTemplateColumns: "auto 1fr", gap: "8px 10px", alignItems: "center" }}>
              {(["net", "gross", "total"] as Basis[]).map((k) => (
                <Fragment key={k}>
                  <label htmlFor={`sc-${k}`}>
                    {k === "net" ? "Net" : k === "gross" ? "Brut" : "Total"}
                    <Note text={NOTES[k]} />
                  </label>
                  <input id={`sc-${k}`} className="num" inputMode="decimal" value={shown(k)} onFocus={(e) => e.target.select()} onChange={(e) => edit(k, e.target.value)} />
                </Fragment>
              ))}
            </div>
            {options}
          </div>
          <div style={{ flex: "1 1 360px", border: "1px dashed #bbb", borderRadius: 6, padding: 14, maxWidth: 480, background: "#fcfcf7" }}>
            <div style={{ fontWeight: 600, marginBottom: 8 }}>Fluturaș de salariu (o lună)</div>
            {breakdown ?? <p className="muted">Scrieți o sumă în stânga.</p>}
          </div>
        </div>
      )}

      {look === "line" && (
        <>
          <div className="bar" style={{ alignItems: "center", fontSize: 16 }}>
            <input aria-label="Suma" className="num" inputMode="decimal" value={amount} onChange={(e) => setAmount(e.target.value)} placeholder="Suma" style={{ fontSize: 20, width: 160 }} />
            <span>lei este salariul</span>
            <select aria-label="Ce sumă e" value={basis} onChange={(e) => setBasis(e.target.value as Basis)} style={{ fontSize: 16 }}>
              <option value="net">net (pe card)</option>
              <option value="gross">brut (în contract)</option>
              <option value="total">total (cost firmă)</option>
            </select>
          </div>
          {res && (
            <p style={{ fontSize: 18 }}>
              Net <b>{money(res.net)}</b> · Brut <b>{money(res.gross)}</b> · Cost firmă <b>{money(res.total)}</b>
              <Note text={`CNAM ${money(res.cnam)}, impozit ${money(res.income_tax)}, CNAS angajator ${money(res.cnas)}`} />
            </p>
          )}
          {options}
        </>
      )}

      {err && <p className="error">{err}</p>}
      {res?.it_park && <p className="muted">Rezident IT Park: fără CNAS, CNAM și impozit pe venit (incluse în impozitul unic).</p>}
    </>
  );
}
