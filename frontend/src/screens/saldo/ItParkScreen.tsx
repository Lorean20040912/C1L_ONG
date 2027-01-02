import { useState } from "react";
import { api } from "../../api/client";
import { useOrgApi } from "../l8/ui";

interface Month {
  revenue: string;
  employees: number;
  avg_salary: string;
  tax_rate_part: string;
  minimum: string;
  tax: string;
  applied: string;
  expense_account: string;
  tax_account: string;
  document_id?: string | null;
}

/** IT Park: impozitul unic 7% din venit, cel puțin 30% din salariul mediu × angajați (sursa IU17). */
export function ItParkScreen() {
  const now = new Date();
  const prev = new Date(now.getFullYear(), now.getMonth() - 1, 1);
  const [y, setY] = useState(prev.getFullYear());
  const [m, setM] = useState(prev.getMonth() + 1);
  const { data, error, reload, orgId } = useOrgApi<Month>(
    `/it-park/${y}/${m}`,
    [y, m],
  );
  const [msg, setMsg] = useState<string | null>(null);

  async function post() {
    try {
      await api(`/organizations/${orgId}/it-park/${y}/${m}/post`, {
        method: "POST",
      });
      setMsg("Impozitul unic a fost înregistrat.");
      reload();
    } catch (e) {
      setMsg((e as Error).message);
    }
  }

  if (error?.includes("rezident IT Park"))
    return (
      <>
        <h1>IT Park — impozitul unic</h1>
        <p className="muted">
          Organizația nu este rezident IT Park, deci aici nu este nimic de
          făcut. Dacă este rezident, bifați statutul în Politica contabilă.
        </p>
      </>
    );

  return (
    <>
      <h1>IT Park — impozitul unic</h1>
      <div className="bar">
        <label>
          Anul{" "}
          <input
            className="b"
            type="number"
            value={y}
            onChange={(e) => setY(Number(e.target.value))}
            style={{ width: 90 }}
          />
        </label>
        <label>
          Luna{" "}
          <input
            className="b"
            type="number"
            min={1}
            max={12}
            value={m}
            onChange={(e) => setM(Number(e.target.value))}
            style={{ width: 60 }}
          />
        </label>
      </div>
      {(error || msg) && (
        <p className={error ? "error" : "muted"} role="status">
          {error ?? msg}
        </p>
      )}
      {data && (
        <table className="grid" style={{ maxWidth: 560 }}>
          <tbody>
            <tr>
              <td>Venitul lunii (credit 611, fără restituiri)</td>
              <td className="num">{data.revenue}</td>
            </tr>
            <tr>
              <td>7% din venit</td>
              <td className="num">{data.tax_rate_part}</td>
            </tr>
            <tr>
              <td>
                Minimul: 30% × {data.avg_salary} × {data.employees} angajați
              </td>
              <td className="num">{data.minimum}</td>
            </tr>
            <tr>
              <td>
                <b>
                  Impozit unic ({data.applied === "minimum" ? "minimul" : "7%"})
                </b>
              </td>
              <td className="num">
                <b>{data.tax}</b>
              </td>
            </tr>
            <tr>
              <td>Înregistrare</td>
              <td>
                Dt {data.expense_account} / Kt {data.tax_account}
                {data.document_id ? " — înregistrat" : ""}
              </td>
            </tr>
          </tbody>
        </table>
      )}
      <button className="b primary" disabled={!data} onClick={post}>
        {data?.document_id ? "Recalculează și înregistrează" : "Înregistrează"}
      </button>
      <p className="muted">
        Salariile rezidenților se calculează fără impozit pe venit, CNAS și CNAM
        (incluse în impozitul unic). Statutul de rezident și salariul mediu pe
        economie se setează în Politica contabilă.
      </p>
    </>
  );
}
