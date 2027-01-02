import { useCallback, useEffect, useState } from "react";
import { api } from "../../api/client";
import { Note } from "../../components/Note";
import { money } from "../../lib/format";
import { useAction } from "../../lib/useAction";
import { useShell } from "../../shell/tabs";
import { Messages } from "../admin/Messages";

interface Row1 {
  code: string;
  label: string;
  indent: number;
  calculated: boolean;
  input: boolean;
  value: string;
}
interface Row3 {
  no: number;
  idnp: string;
  name: string;
  income_code: string;
  income: string;
  personal: string;
  dependents: string;
  exemptions: string;
  cnam: string;
  tax: string;
}
interface Row7 {
  no: string;
  code: string;
  name: string;
  base: string;
  calculated: string;
  facilities: string;
  payable: string;
}
interface Unif25 {
  year: number;
  header: Record<string, string | null>;
  rate: string;
  table1: Row1[];
  annex1: { code: string; base: string; rate: string; tax: string };
  table3: Row3[];
  table7: Row7[];
  table7_total: string;
  warnings: string[];
}

const NOTE =
  "Declarația unificată (Ordinul SFS nr.300 din 05.06.2025) se depune anual de ÎI și GȚ, până la 25 martie. " +
  "Veniturile și cheltuielile vin din registrul-jurnal; rândurile cu chenar se completează de contabil, restul se calculează. " +
  "Se depune prin e-Cabinet (SIA „Declarație electronică”): transcrieți cifrele de aici în formular.";

const CATS: [string, string][] = [
  ["A", "Întreprindere individuală"],
  ["B", "Gospodărie țărănească (de fermier)"],
];

/** UNIF25: Tabelul 1 (impozitul pe venit), Tabelul 3 (salariile) și Tabelul 7 (taxele locale), ca în formular. */
export function Unif25Screen() {
  const { orgId } = useShell();
  const [year, setYear] = useState(
    new Date().getFullYear() - (new Date().getMonth() < 3 ? 1 : 0),
  );
  const key = `unif25.${orgId}.${year}`;
  const [inputs, setInputs] = useState<Record<string, string>>({});
  useEffect(
    () => setInputs(JSON.parse(localStorage.getItem(key) ?? "{}")),
    [key],
  );
  const [data, setData] = useState<Unif25 | null>(null);
  const { busy, error, run } = useAction();

  const load = useCallback(
    (vals: Record<string, string>) => {
      const q = new URLSearchParams();
      for (const [k, v] of Object.entries(vals))
        if (v.trim()) q.set(`r${k}`, v.trim());
      localStorage.setItem(`unif25.${orgId}.${year}`, JSON.stringify(vals));
      run(async () =>
        setData(
          await api<Unif25>(
            `/organizations/${orgId}/reports/unif25/${year}?${q}`,
          ),
        ),
      );
    },
    [orgId, year, run],
  );
  useEffect(
    () =>
      load(JSON.parse(localStorage.getItem(`unif25.${orgId}.${year}`) ?? "{}")),
    [load, orgId, year],
  );

  const h = data?.header ?? {};
  const box: React.CSSProperties = {
    border: "1px solid #bbb",
    padding: "6px 10px",
    borderRadius: 4,
  };
  const num: React.CSSProperties = { textAlign: "right", whiteSpace: "nowrap" };

  return (
    <>
      <h1>
        UNIF25 — declarația unificată <Note text={NOTE} />
      </h1>
      <div className="bar no-print">
        <label htmlFor="unif-year" className="muted">
          Anul
        </label>
        <input
          id="unif-year"
          className="b"
          type="number"
          style={{ width: 90 }}
          value={year}
          onChange={(e) => setYear(Number(e.target.value) || year)}
        />
        <button
          className="b primary"
          onClick={() => load(inputs)}
          disabled={busy}
        >
          Calculează
        </button>
      </div>
      <Messages error={error} info={null} />
      {data && data.warnings.length > 0 && (
        <div className="hint keep">
          {data.warnings.map((w) => (
            <div key={w}>{w}</div>
          ))}
        </div>
      )}
      {data && (
        <>
          <div
            style={{
              display: "grid",
              gridTemplateColumns: "minmax(240px, 1fr) 2fr",
              gap: 10,
              margin: "10px 0",
              maxWidth: 1100,
            }}
          >
            <div style={box}>
              <div className="muted small">Categoria contribuabilului</div>
              {CATS.map(([l, t]) => (
                <div
                  key={l}
                  style={{ fontWeight: h.category === l ? 600 : 400 }}
                >
                  {h.category === l ? "☑" : "☐"} {l}. {t}
                </div>
              ))}
            </div>
            <div
              style={{
                ...box,
                display: "grid",
                gridTemplateColumns: "auto 1fr",
                gap: "4px 12px",
                alignContent: "start",
              }}
            >
              <span className="muted">Perioada fiscală</span>
              <b>{h.year}</b>
              <span className="muted">Denumirea</span>
              <span>{h.name}</span>
              <span className="muted">Codul fiscal</span>
              <span>{h.idno}</span>
              <span className="muted">CUATM / CAEM</span>
              <span>
                {h.cuatm || <span className="bad">necompletat</span>} /{" "}
                {h.caem || <span className="bad">necompletat</span>}
              </span>
            </div>
          </div>

          <h2>Tabelul nr.1 — impozitul pe venit</h2>
          <table className="t" style={{ maxWidth: 1100 }}>
            <thead>
              <tr>
                <th>Indicatori</th>
                <th>Cod rând</th>
                <th style={num}>Suma, lei</th>
              </tr>
            </thead>
            <tbody>
              {data.table1.map((r) => (
                <tr key={r.code}>
                  <td
                    style={{
                      paddingLeft: 8 + r.indent * 20,
                      fontWeight: ["090", "120", "190"].includes(r.code)
                        ? 600
                        : 400,
                    }}
                  >
                    {r.label}
                  </td>
                  <td>{r.code}</td>
                  <td style={num}>
                    {r.input ? (
                      <input
                        className="b"
                        style={{ width: 120, textAlign: "right" }}
                        aria-label={`Rândul ${r.code}`}
                        placeholder={money(r.value)}
                        value={inputs[r.code] ?? ""}
                        onChange={(e) =>
                          setInputs({ ...inputs, [r.code]: e.target.value })
                        }
                        onBlur={() => load(inputs)}
                        onKeyDown={(e) => e.key === "Enter" && load(inputs)}
                      />
                    ) : (
                      money(r.value)
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="muted small">
            Anexa 1, rândul {data.annex1.code}: {money(data.annex1.base)} ×{" "}
            {data.annex1.rate}% = <b>{money(data.annex1.tax)}</b>
          </p>

          <h2>Tabelul nr.3 — plățile salariale și impozitul reținut</h2>
          {data.table3.length === 0 ? (
            <p className="muted">Fără salarii calculate în {data.year}.</p>
          ) : (
            <table className="t">
              <thead>
                <tr>
                  <th>Nr.</th>
                  <th>Cod fiscal</th>
                  <th>Nume, prenume</th>
                  <th>Sursa</th>
                  <th style={num}>Venit</th>
                  <th style={num}>Scutiri P</th>
                  <th style={num}>Scutiri N</th>
                  <th style={num}>Total scutiri</th>
                  <th style={num}>CNAM</th>
                  <th style={num}>Impozit reținut</th>
                </tr>
              </thead>
              <tbody>
                {data.table3.map((r) => (
                  <tr key={`${r.no}`}>
                    <td>{r.no}</td>
                    <td>{r.idnp}</td>
                    <td>{r.name}</td>
                    <td>{r.income_code}</td>
                    <td style={num}>{money(r.income)}</td>
                    <td style={num}>{money(r.personal)}</td>
                    <td style={num}>{money(r.dependents)}</td>
                    <td style={num}>{money(r.exemptions)}</td>
                    <td style={num}>{money(r.cnam)}</td>
                    <td style={num}>{money(r.tax)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}

          <h2>Tabelul nr.7 — taxele locale și impozitele pe proprietate</h2>
          <table className="t" style={{ maxWidth: 1100 }}>
            <thead>
              <tr>
                <th>Nr.</th>
                <th>Denumirea</th>
                <th style={num}>Baza</th>
                <th style={num}>Calculat</th>
                <th style={num}>Facilități</th>
                <th style={num}>Spre plată</th>
              </tr>
            </thead>
            <tbody>
              {data.table7.map((r) => (
                <tr key={r.no} className={Number(r.calculated) ? "" : "muted"}>
                  <td>{r.no}</td>
                  <td>{r.name}</td>
                  <td style={num}>{money(r.base)}</td>
                  <td style={num}>{money(r.calculated)}</td>
                  <td style={num}>{money(r.facilities)}</td>
                  <td style={num}>{money(r.payable)}</td>
                </tr>
              ))}
              <tr>
                <td />
                <td>
                  <b>Total</b>
                </td>
                <td colSpan={3} />
                <td style={num}>
                  <b>{money(data.table7_total)}</b>
                </td>
              </tr>
            </tbody>
          </table>
          <p className="muted small">
            Aici nu se calculează: anexele 2–9 la Tabelul nr.1 (inclusiv Anexa 3
            — plata în rate), Tabelul nr.4 (nerezidenți) și Tabelul nr.6 (pe
            localități); acestea se completează în e-Cabinet.
          </p>
          <div className="bar no-print" style={{ marginTop: 16 }}>
            <button className="b" onClick={() => window.print()}>
              Tipărește
            </button>
          </div>
        </>
      )}
    </>
  );
}
