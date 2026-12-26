import { useState } from "react";
import { api } from "../../api/client";
import { Note } from "../../components/Note";
import { useAction } from "../../lib/useAction";
import { useShell } from "../../shell/tabs";
import { Messages } from "../admin/Messages";

type Row = { row: string; name: string; unit: string; value: string };
const num: React.CSSProperties = { textAlign: "right", whiteSpace: "nowrap" };
const nr = (v: string | null | undefined) =>
  v === null || v === undefined ? "X" : v.replace(".", ",");

const M1_NOTE =
  "Chestionarul M1 (Ordinul BNS nr.26 din 31.03.2026), trimestrial, până la 25 a lunii următoare. " +
  "Se calculează din salarii, contracte și absențe: numărul mediu în echivalent timp complet (norma din contract), " +
  "fără zilele de concediu fără plată / medical. Valorile — cu o zecimală, în mii lei / mii ore-om. Se transcriu pe raportare.gov.md.";
const M3_NOTE =
  "Chestionarul M3 (Ordinul BNS nr.135 din 01.12.2025), anual. Rândul „Femei” se completează din fișa angajatului (câmpul „Sexul”). " +
  "Sumele pe care aplicația nu le are (în natură, concedieri, Cap. V rd.5–11) se introduc mai jos. Se transcriu pe raportare.gov.md.";

function Rows({ rows }: { rows: Row[] }) {
  return (
    <table className="t" style={{ maxWidth: 1000 }}>
      <thead>
        <tr>
          <th>Nr. rd.</th>
          <th>Indicatorii</th>
          <th>U.M.</th>
          <th style={num}>Total unitate</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((r) => (
          <tr key={r.row}>
            <td>{r.row}</td>
            <td
              style={{
                paddingLeft:
                  r.name.startsWith("din") || r.name.startsWith("În ") ? 24 : 8,
              }}
            >
              {r.name}
            </td>
            <td className="muted">{r.unit}</td>
            <td style={num}>{nr(r.value)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/** M1 „Câștigurile salariale și locurile de muncă vacante”, trimestrial, ca în chestionarul BNS 2026. */
export function M1Report() {
  const { orgId } = useShell();
  const now = new Date();
  const [p, setP] = useState({
    year: now.getFullYear(),
    quarter: Math.floor(now.getMonth() / 3) + 1,
    vacancies: "",
    overtime: "",
  });
  const [data, setData] = useState<{ rows: Row[]; cap2: Row[] | null } | null>(
    null,
  );
  const { busy, error, run } = useAction();
  const load = () =>
    run(async () =>
      setData(
        await api(
          `/organizations/${orgId}/l5/reports/m1/${p.year}/${p.quarter}?vacancies=${Number(p.vacancies) || 0}&overtime_hours=${Number(p.overtime) || 0}`,
        ),
      ),
    );
  return (
    <>
      <h1>
        M1 — câștigurile salariale și locurile de muncă vacante{" "}
        <Note text={M1_NOTE} />
      </h1>
      <div className="bar no-print">
        <label htmlFor="m1-y" className="muted">
          Anul
        </label>
        <input
          id="m1-y"
          className="b"
          type="number"
          style={{ width: 90 }}
          value={p.year}
          onChange={(e) => setP({ ...p, year: Number(e.target.value) })}
        />
        <label htmlFor="m1-q" className="muted">
          Trimestrul
        </label>
        <select
          id="m1-q"
          className="b"
          value={p.quarter}
          onChange={(e) => setP({ ...p, quarter: Number(e.target.value) })}
        >
          {[1, 2, 3, 4].map((q) => (
            <option key={q} value={q}>
              {q}
            </option>
          ))}
        </select>
        <label htmlFor="m1-v" className="muted">
          Locuri vacante
        </label>
        <input
          id="m1-v"
          className="b"
          style={{ width: 70 }}
          inputMode="numeric"
          value={p.vacancies}
          onChange={(e) => setP({ ...p, vacancies: e.target.value })}
        />
        <label htmlFor="m1-o" className="muted">
          Ore suplimentare
        </label>
        <input
          id="m1-o"
          className="b"
          style={{ width: 80 }}
          inputMode="decimal"
          value={p.overtime}
          onChange={(e) => setP({ ...p, overtime: e.target.value })}
        />
        <button className="b primary" disabled={busy} onClick={load}>
          Generează
        </button>
      </div>
      <Messages error={error} info={null} />
      {data && (
        <>
          <h2>
            Capitolul I. Numărul salariaților, timpul de lucru, sumele brute
            calculate și locurile de muncă vacante
          </h2>
          <Rows rows={data.rows} />
          {data.cap2 && (
            <>
              <h2>
                Capitolul II. Repartizarea salariaților conform mărimii
                salariului calculat pentru luna septembrie
              </h2>
              <Rows rows={data.cap2} />
            </>
          )}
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

type Cells = Record<string, string | null>;
interface M3 {
  year: number;
  activities: { row: string; name: string; caem: string }[];
  cap1: { total: Cells; women: Cells };
  cap2: { total: Cells; women: Cells };
  cap3: { row: string; name: string; c1: number; c2: number; c3: string }[];
  cap5: { row: string; name: string; value: string }[];
  women_known: boolean;
}
const EXTRA: [string, string][] = [
  ["in_kind", "Drepturi în natură (Cap. II col.5)"],
  ["dismissal", "Indemnizații de concediere, pensionare (Cap. V rd.3.1)"],
  ["other_social", "Alte prestații sociale (Cap. V rd.3.2)"],
  ["training", "Formarea profesională (rd.4)"],
  ["other", "Alte cheltuieli cu forța de muncă (rd.5)"],
  ["r6", "Echipament de protecție (rd.6)"],
  ["r7", "Angajarea de personal (rd.7)"],
  ["r8", "Alimentație de protecție (rd.8)"],
  ["r9", "Examene medicale (rd.9)"],
  ["r10", "Materiale igienico-sanitare (rd.10)"],
  ["r11", "Subvenții de la stat (rd.11)"],
];

function ActivityTable({
  d,
  cols,
  heads,
  part,
}: {
  d: M3;
  cols: string[];
  heads: string[];
  part: "cap1" | "cap2";
}) {
  return (
    <table className="t">
      <thead>
        <tr>
          <th>Nr. rd.</th>
          <th>Activități conform CAEM</th>
          <th>Cod CAEM</th>
          <th>Salariați</th>
          {heads.map((h, i) => (
            <th key={h} style={{ ...num, whiteSpace: "normal", maxWidth: 120, fontSize: 12, verticalAlign: "bottom" }} title={h}>
              {i + 1}. {h}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {d.activities.flatMap((a) =>
          (["total", "women"] as const).map((k) => (
            <tr key={a.row + k}>
              <td>{a.row}</td>
              <td>{k === "total" ? a.name : ""}</td>
              <td>{k === "total" ? a.caem : ""}</td>
              <td>{k === "total" ? "Total" : "Femei"}</td>
              {cols.map((c) => (
                <td key={c} style={num}>
                  {nr(d[part][k][c])}
                </td>
              ))}
            </tr>
          )),
        )}
      </tbody>
    </table>
  );
}

/** M3 „Câștigurile salariale și costul forței de muncă”, anual, ca în chestionarul BNS 2026. */
export function M3Report() {
  const { orgId } = useShell();
  const [year, setYear] = useState(
    new Date().getFullYear() - (new Date().getMonth() < 11 ? 1 : 0),
  );
  const [extra, setExtra] = useState<Record<string, string>>({});
  const [d, setD] = useState<M3 | null>(null);
  const { busy, error, run } = useAction();
  const load = () => {
    const q = new URLSearchParams();
    for (const [k, v] of Object.entries(extra))
      if (v.trim()) q.set(k === "other" ? "other_costs" : k, v.trim());
    run(async () =>
      setD(await api<M3>(`/organizations/${orgId}/l5/reports/m3/${year}?${q}`)),
    );
  };
  return (
    <>
      <h1>
        M3 — câștigurile salariale și costul forței de muncă{" "}
        <Note text={M3_NOTE} />
      </h1>
      <div className="bar no-print">
        <label htmlFor="m3-y" className="muted">
          Anul
        </label>
        <input
          id="m3-y"
          className="b"
          type="number"
          style={{ width: 90 }}
          value={year}
          onChange={(e) => setYear(Number(e.target.value))}
        />
        <button className="b primary" disabled={busy} onClick={load}>
          Generează
        </button>
      </div>
      <details className="no-print" style={{ margin: "8px 0" }}>
        <summary>Sume introduse manual (lei)</summary>
        <div className="form">
          {EXTRA.map(([k, t]) => (
            <span key={k} style={{ display: "contents" }}>
              <label htmlFor={`m3-${k}`}>{t}</label>
              <input
                id={`m3-${k}`}
                inputMode="decimal"
                value={extra[k] ?? ""}
                onChange={(e) => setExtra({ ...extra, [k]: e.target.value })}
              />
            </span>
          ))}
        </div>
      </details>
      <Messages error={error} info={null} />
      {d && (
        <>
          {!d.women_known && (
            <div className="hint keep">
              Completați „Sexul” în fișele angajaților: rândurile „Femei” arată
              acum 0.
            </div>
          )}
          <h2>
            Cap. I. Numărul salariaților (fără ucenici) și timpul de lucru
          </h2>
          <ActivityTable
            d={d}
            part="cap1"
            cols={["c1", "c2", "c3", "c4", "c5", "c6", "c7", "c8", "c9"]}
            heads={[
              "Efectivul la sfârșitul anului",
              "Numărul mediu, total",
              "în timp complet",
              "în timp parțial",
              "parțial în echivalent timp complet",
              "Timp lucrat, complet (mii ore-om)",
              "Timp lucrat, parțial",
              "Timp plătit nelucrat, complet",
              "Timp plătit nelucrat, parțial",
            ]}
          />
          <h2>
            Cap. II. Sume brute calculate salariaților (fără ucenici), mii lei
          </h2>
          <ActivityTable
            d={d}
            part="cap2"
            cols={["c1", "c2", "c3", "c4", "c5", "c6", "c7"]}
            heads={[
              "Sume brute, total (2+4+5)",
              "Pentru timpul lucrat",
              "din care premii neregulate",
              "Pentru timpul nelucrat",
              "Drepturi în natură",
              "Prime de asigurare medicală",
              "Impozitul pe venit",
            ]}
          />
          <h2>
            Cap. III. Alte categorii de persoane necuprinse în Cap. I și Cap. II
          </h2>
          <table className="t" style={{ maxWidth: 1000 }}>
            <thead>
              <tr>
                <th>Nr. rd.</th>
                <th>Categorii de persoane ocupate</th>
                <th style={num}>Persoane, total</th>
                <th style={num}>din care femei</th>
                <th style={num}>Sume brute, mii lei</th>
              </tr>
            </thead>
            <tbody>
              {d.cap3.map((r) => (
                <tr key={r.row}>
                  <td>{r.row}</td>
                  <td>{r.name}</td>
                  <td style={num}>{r.c1}</td>
                  <td style={num}>{r.c2}</td>
                  <td style={num}>{nr(r.c3)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <h2>Cap. V. Alte cheltuieli cu forța de muncă</h2>
          <table className="t" style={{ maxWidth: 1000 }}>
            <thead>
              <tr>
                <th>Nr. rd.</th>
                <th />
                <th style={num}>Sume brute, mii lei</th>
              </tr>
            </thead>
            <tbody>
              {d.cap5.map((r) => (
                <tr key={r.row}>
                  <td>{r.row}</td>
                  <td style={{ fontWeight: r.row === "1" ? 600 : 400 }}>
                    {r.name}
                  </td>
                  <td style={num}>{nr(r.value)}</td>
                </tr>
              ))}
            </tbody>
          </table>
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
