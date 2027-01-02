import { useEffect, useState } from "react";
import { api } from "../../api/client";
import type { Ipc21 } from "../../api/payroll";
import { day, money } from "../../lib/format";

interface OrgHead {
  name: string;
  idno: string;
  cuatm: string | null;
  caem: string | null;
  cnas_code: string | null;
  sfs_office: string | null;
  phone: string | null;
  email: string | null;
  director_name: string | null;
  chief_accountant_name: string | null;
}

const cell: React.CSSProperties = { border: "1px solid #555", padding: "3px 6px", verticalAlign: "top" };
const head: React.CSSProperties = { ...cell, background: "#d9d9d9", fontWeight: 600, textAlign: "center", fontSize: 12 };
const yellow: React.CSSProperties = { ...cell, background: "#fff9d6", textAlign: "right" };
const shaded: React.CSSProperties = { ...cell, background: "#cfe3cf", textAlign: "center", color: "#333" };
const X = <span>X</span>;

/** Coloanele care nu se completează pe un rând (în formular sunt hașurate cu „X”). */
function blocked(row: string, col: 5 | 6): boolean {
  if (col === 6) return !(row === "11" || row === "12");
  return row === "32";
}

/** Darea de seamă IPC21 așa cum arată pe hârtie / în e-Cabinet: antetul, Tabelul 1 și Tabelul 2 (ca în 1C). */
export function Ipc21Form({ orgId, report, correction }: { orgId: string; report: Ipc21; correction: boolean }) {
  const [org, setOrg] = useState<OrgHead | null>(null);
  useEffect(() => {
    api<OrgHead>(`/organizations/${orgId}/info`).then(setOrg, () => setOrg(null));
  }, [orgId]);
  const period = `L/${String(report.month).padStart(2, "0")}/${report.year}`;
  const totalBase = report.nominal.reduce((s, n) => s + Number(n.base), 0);
  const totalContribution = report.nominal.reduce((s, n) => s + Number(n.contribution), 0);

  return (
    <div className="ipc-form" style={{ background: "#fff", padding: 12, maxWidth: 1180, fontSize: 13 }}>
      <div style={{ textAlign: "right", fontSize: 12, fontStyle: "italic" }}>Anexa nr. 1 la Ordinul Ministerului Finanțelor nr. 94 din 30 iulie 2020</div>
      <div style={{ fontWeight: 600, margin: "6px 0" }}>Forma IPC21</div>
      <div style={{ ...head, fontSize: 13 }}>
        DAREA DE SEAMĂ privind reținerea impozitului pe venit, a primelor de asigurare obligatorie de asistență medicală și a contribuțiilor de asigurări
        sociale de stat obligatorii calculate
      </div>
      <table style={{ borderCollapse: "collapse", width: "100%", marginTop: 6 }}>
        <tbody>
          <tr>
            <td style={cell} colSpan={2}>
              Denumirea contribuabilului
              <div style={yellow}>
                <b>{org?.name ?? ""}</b>
              </div>
            </td>
            <td style={cell}>
              Serviciul Fiscal de Stat
              <div style={yellow}>{org?.sfs_office ?? ""}</div>
            </td>
            <td style={cell}>
              Codul genului principal de activitate conform CAEM
              <div style={yellow}>{org?.caem ?? ""}</div>
            </td>
          </tr>
          <tr>
            <td style={cell}>
              Rezidentul parcurilor IT
              <div style={{ ...yellow, width: 26, height: 18 }} />
            </td>
            <td style={cell}>
              Codul fiscal
              <div style={yellow}>
                <b>{org?.idno ?? ""}</b>
              </div>
            </td>
            <td style={cell}>
              Codul localității (CUATM)
              <div style={yellow}>{org?.cuatm ?? ""}</div>
            </td>
            <td style={cell}>
              Data prezentării
              <div style={yellow} />
            </td>
          </tr>
          <tr>
            <td style={cell}>
              Tipul dării de seamă
              <div>
                {correction ? "☐" : "☑"} primară &nbsp; {correction ? "☑" : "☐"} de corectare
              </div>
            </td>
            <td style={cell}>
              Codul CNAS
              <div style={yellow}>
                <b>{org?.cnas_code ?? ""}</b>
              </div>
            </td>
            <td style={cell}>
              Perioada fiscală
              <div style={yellow}>
                <b>{period}</b>
              </div>
            </td>
            <td style={cell}>
              Date de contact: tel. {org?.phone ?? ""} · e-mail {org?.email ?? ""}
            </td>
          </tr>
        </tbody>
      </table>

      <div style={{ ...head, marginTop: 10 }}>
        Tabelul nr. 1. Suma venitului achitat, impozitul pe venit și primele de asigurare obligatorie de asistență medicală reținute din acesta
      </div>
      <table style={{ borderCollapse: "collapse", width: "100%" }}>
        <thead>
          <tr>
            <th style={head}>Cod</th>
            <th style={head}>Tipul sursei de venit</th>
            <th style={head}>Codul sursei de venit</th>
            <th style={head}>Venitul calculat și îndreptat spre achitare (lei)</th>
            <th style={head}>Impozitul pe venit reținut (lei)</th>
            <th style={head}>Suma primelor de asigurare obligatorie de asistență medicală reținute (lei)</th>
          </tr>
          <tr>
            {[1, 2, 3, 4, 5, 6].map((n) => (
              <th key={n} style={{ ...head, fontWeight: 400 }}>
                {n}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {report.table1.map((r) => (
            <tr key={r.row}>
              <td style={{ ...cell, textAlign: "center" }}>{r.row}</td>
              <td style={cell}>{r.title}</td>
              <td style={{ ...cell, textAlign: "center", fontWeight: 600 }}>{r.code}</td>
              <td style={yellow}>{Number(r.c4) ? money(r.c4) : ""}</td>
              <td style={blocked(r.row, 5) ? shaded : yellow}>{blocked(r.row, 5) ? X : Number(r.c5) ? money(r.c5) : ""}</td>
              <td style={blocked(r.row, 6) ? shaded : yellow}>{blocked(r.row, 6) ? X : Number(r.c6) ? money(r.c6) : ""}</td>
            </tr>
          ))}
          <tr>
            <td style={{ ...cell, textAlign: "center" }}>61</td>
            <td style={{ ...cell, fontWeight: 600 }} colSpan={2}>
              TOTAL
            </td>
            <td style={{ ...yellow, fontWeight: 600 }}>{money(report.total.c4)}</td>
            <td style={{ ...yellow, fontWeight: 600 }}>{money(report.total.c5)}</td>
            <td style={{ ...yellow, fontWeight: 600 }}>{money(report.total.c6)}</td>
          </tr>
        </tbody>
      </table>
      <div style={{ textAlign: "right", margin: "4px 0" }}>
        Suma de control: <b>{money(report.control_sum)}</b>
      </div>

      <div style={{ ...head, marginTop: 10 }}>
        Tabelul nr. 2. Declarație privind calcularea și utilizarea contribuțiilor de asigurări sociale de stat obligatorii și informația privind evidența
        nominală a asiguraților în sistemul public de asigurări sociale
      </div>
      <table style={{ borderCollapse: "collapse", width: "100%" }}>
        <thead>
          <tr>
            <th style={head} rowSpan={2}>
              Nr. crt.
            </th>
            <th style={head} rowSpan={2}>
              Numele, prenumele persoanei asigurate
            </th>
            <th style={head} rowSpan={2}>
              Numărul de identificare (IDNP)
            </th>
            <th style={head} rowSpan={2}>
              Cod personal de asigurare socială (CPAS)
            </th>
            <th style={head} colSpan={2}>
              Perioada de muncă și de incapacitate temporară de muncă
            </th>
            <th style={head} rowSpan={2}>
              Categoria persoanei asigurate
            </th>
            <th style={head} rowSpan={2}>
              Tariful contribuției (%)
            </th>
            <th style={head} rowSpan={2}>
              Baza de calcul a contribuției
            </th>
            <th style={head} rowSpan={2}>
              Indemnizația pentru incapacitatea temporară de muncă
            </th>
            <th style={head} rowSpan={2}>
              Contribuția de asigurări sociale calculată
            </th>
          </tr>
          <tr>
            <th style={head}>de la data</th>
            <th style={head}>până la data</th>
          </tr>
        </thead>
        <tbody>
          {report.nominal.map((n) => (
            <tr key={n.no}>
              <td style={{ ...cell, textAlign: "center" }}>{n.no}</td>
              <td style={{ ...cell, textTransform: "uppercase" }}>{n.full_name}</td>
              <td style={{ ...cell, textAlign: "center" }}>{n.idnp_masked}</td>
              <td style={{ ...cell, textAlign: "center", color: n.cpas ? undefined : "#b00" }}>{n.cpas ?? "lipsește"}</td>
              <td style={{ ...cell, textAlign: "center" }}>{day(n.period_start)}</td>
              <td style={{ ...cell, textAlign: "center" }}>{day(n.period_end)}</td>
              <td style={{ ...cell, textAlign: "center" }}>{n.insured_category}</td>
              <td style={{ ...cell, textAlign: "center" }}>{Number(n.tariff)}%</td>
              <td style={yellow}>{money(n.base)}</td>
              <td style={yellow} />
              <td style={yellow}>{money(n.contribution)}</td>
            </tr>
          ))}
          <tr>
            <td style={{ ...cell, fontWeight: 600, textAlign: "center" }} colSpan={8}>
              TOTAL (lei, bani)
            </td>
            <td style={{ ...yellow, fontWeight: 600 }}>{money(totalBase)}</td>
            <td style={shaded} />
            <td style={{ ...yellow, fontWeight: 600 }}>{money(totalContribution)}</td>
          </tr>
          <tr>
            <td style={{ ...cell, fontWeight: 600 }} colSpan={11}>
              1. Contribuții de asigurări sociale datorate de angajator, inclusiv:
            </td>
          </tr>
          {report.tariffs.map((t) => (
            <tr key={t.row}>
              <td style={cell} colSpan={6}>
                {t.row}
              </td>
              <td style={shaded}>{X}</td>
              <td style={{ ...cell, textAlign: "center" }}>{Number(t.tariff)}%</td>
              <td style={yellow}>{Number(t.c9) ? money(t.c9) : ""}</td>
              <td style={shaded}>{X}</td>
              <td style={yellow}>{Number(t.c11) ? money(t.c11) : ""}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <div style={{ display: "flex", justifyContent: "space-between", marginTop: 18 }}>
        <span>Conducătorul: ____________ {org?.director_name ?? ""}</span>
        <span>Contabil-șef: ____________ {org?.chief_accountant_name ?? ""}</span>
      </div>
    </div>
  );
}
