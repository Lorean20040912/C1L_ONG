import { useCallback, useEffect, useState } from "react";
import { api, openFile } from "../../api/client";
import { money } from "../../lib/format";
import { useAction } from "../../lib/useAction";
import { POSTING_ROLES, can, useShell } from "../../shell/tabs";
import { Messages, ReadOnlyNote } from "../admin/Messages";

interface Asset {
  id: string;
  kind: string;
  inventory_no: string;
  name: string;
  cost: string;
  method: string;
  norm_months: number | null;
  norm_km: string | null;
  used_km: string;
  amortized: string;
  residual: string;
  status: string;
  vehicle: string | null;
}
const KIND: Record<string, string> = {
  omvsd: "OMVSD",
  tire: "Anvelopă",
  battery: "Baterie",
};
const STATUS: Record<string, string> = {
  stock: "În depozit",
  in_use: "În exploatare",
  returned: "Returnat",
  retired: "Retras",
};

/** Registrul obiectelor în exploatare: OMVSD, anvelope, baterii (6.5, 6.6). */
export function DepozitAssets() {
  const { orgId, role } = useShell();
  const base = `/organizations/${orgId}/depozit/assets`;
  const editable = can(role, POSTING_ROLES);
  const [rows, setRows] = useState<Asset[]>([]);
  const [f, setF] = useState({
    kind: "omvsd",
    no: "",
    name: "",
    cost: "",
    method: "full",
    months: "",
    km: "",
    vehicle: "",
    purpose: "",
  });
  const { busy, error, info, run, setError } = useAction();
  const load = useCallback(() => {
    api<Asset[]>(base)
      .then(setRows)
      .catch((e: Error) => setError(e.message));
  }, [base, setError]);
  useEffect(load, [load]);
  const [people, setPeople] = useState<{ id: string; full_name: string }[]>([]);
  const [ov2, setOv2] = useState("");
  useEffect(() => {
    api<{ id: string; full_name: string }[]>(`/organizations/${orgId}/persons`)
      .then(setPeople)
      .catch(() => setPeople([]));
  }, [orgId]);
  const add = () =>
    run(async () => {
      await api(base, {
        method: "POST",
        body: {
          kind: f.kind,
          inventory_no: f.no.trim(),
          name: f.name.trim(),
          cost: f.cost.replace(",", "."),
          method: f.kind === "omvsd" ? f.method : "linear",
          norm_months: f.months ? Number(f.months) : null,
          norm_km: f.km ? f.km.replace(",", ".") : null,
          vehicle: f.vehicle || null,
          usage_purpose: f.purpose || null,
        },
      });
      setF({
        ...f,
        no: "",
        name: "",
        cost: "",
        months: "",
        km: "",
        vehicle: "",
        purpose: "",
      });
      load();
      return "Obiectul a fost adăugat.";
    });
  return (
    <>
      <h1>Obiecte în exploatare (OMVSD, anvelope, baterii)</h1>
      <Messages error={error} info={info} />
      <ReadOnlyNote show={!editable} what="registrul nu se poate modifica" />
      <div className="bar">
        <label htmlFor="ov2-p">Fișa OV-2 a angajatului</label>
        <select id="ov2-p" value={ov2} onChange={(e) => setOv2(e.target.value)}>
          <option value="">— alegeți persoana —</option>
          {people.map((p) => (
            <option key={p.id} value={p.id}>
              {p.full_name}
            </option>
          ))}
        </select>
        <button
          className="b"
          disabled={!ov2}
          title="Formularul tipizat OV-2: OMVSD eliberate și restituite, din documentele înregistrate"
          onClick={() =>
            run(() => openFile(`/organizations/${orgId}/depozit/ov2/${ov2}`))
          }
        >
          Tipărește OV-2
        </button>
      </div>
      <table className="grid">
        <thead>
          <tr>
            <th>Nr. inventar</th>
            <th>Denumire</th>
            <th>Tip</th>
            <th className="num">Cost</th>
            <th>Metoda</th>
            <th className="num">Uzură</th>
            <th className="num">Rămas</th>
            <th className="num">Km</th>
            <th>Stare</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((a) => (
            <tr key={a.id}>
              <td>{a.inventory_no}</td>
              <td>
                {a.name}
                {a.vehicle ? ` (${a.vehicle})` : ""}
              </td>
              <td>{KIND[a.kind]}</td>
              <td className="num">{money(a.cost)}</td>
              <td>{a.method === "full" ? "100%" : "liniar"}</td>
              <td className="num">{money(a.amortized)}</td>
              <td className="num">{money(a.residual)}</td>
              <td className="num">
                {a.norm_km ? `${a.used_km} / ${a.norm_km}` : ""}
              </td>
              <td>{STATUS[a.status]}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {editable && (
        <details className="add">
          <summary>+ Obiect nou</summary>
          <div className="form">
            <label>Tip</label>
            <select
              value={f.kind}
              onChange={(e) => setF({ ...f, kind: e.target.value })}
            >
              {Object.entries(KIND).map(([v, l]) => (
                <option key={v} value={v}>
                  {l}
                </option>
              ))}
            </select>
            <label>Nr. inventar</label>
            <input
              value={f.no}
              onChange={(e) => setF({ ...f, no: e.target.value })}
            />
            <label>Denumire</label>
            <input
              value={f.name}
              onChange={(e) => setF({ ...f, name: e.target.value })}
            />
            <label>Cost</label>
            <input
              value={f.cost}
              onChange={(e) => setF({ ...f, cost: e.target.value })}
            />
            {f.kind === "omvsd" ? (
              <>
                <label>Metoda</label>
                <select
                  value={f.method}
                  onChange={(e) => setF({ ...f, method: e.target.value })}
                >
                  <option value="full">100% la darea în exploatare</option>
                  <option value="linear">Liniară (rambursare pe luni)</option>
                </select>
                {f.method === "linear" && (
                  <>
                    <label>Luni</label>
                    <input
                      value={f.months}
                      onChange={(e) => setF({ ...f, months: e.target.value })}
                    />
                  </>
                )}
                <label>Destinația de utilizare</label>
                <input
                  value={f.purpose}
                  onChange={(e) => setF({ ...f, purpose: e.target.value })}
                />
              </>
            ) : (
              <>
                <label>Norma de parcurs (km)</label>
                <input
                  value={f.km}
                  onChange={(e) => setF({ ...f, km: e.target.value })}
                />
                <label>Autovehicul</label>
                <input
                  value={f.vehicle}
                  onChange={(e) => setF({ ...f, vehicle: e.target.value })}
                />
              </>
            )}
            <button
              className="b primary"
              disabled={busy || !f.no || !f.name || !f.cost}
              onClick={add}
            >
              Adaugă
            </button>
          </div>
        </details>
      )}
    </>
  );
}
