import { useCallback, useEffect, useState } from "react";
import { api } from "../../api/client";
import { useAction } from "../../lib/useAction";
import { money } from "../../lib/format";
import { tabForLink, useShell } from "../../shell/tabs";
import { Messages } from "../admin/Messages";

interface Product {
  stock_item_id: string;
  code: string | null;
  name: string;
  unit: string | null;
  quantity: string;
  cost: string;
  unit_cost: string | null;
  planned_price: string | null;
  variance_percent: string | null;
  reports: number;
}
interface Part {
  key: string;
  label: string;
  amount: string;
  percent: string;
}
interface Report {
  products: Product[];
  structure: Part[];
  costs_811: string;
  produced: string;
  left_811: string;
  notes: string[];
}

const COLORS: Record<string, string> = {
  materials: "#3a6ea5",
  salary: "#3a8f4e",
  amortization: "#8a6d3b",
  overhead: "#7d5ba6",
  services: "#d9a520",
  other: "#8c959f",
};

const iso = (d: Date) => d.toISOString().slice(0, 10);
function monthBounds(offset = 0): [string, string] {
  const now = new Date();
  const a = new Date(Date.UTC(now.getFullYear(), now.getMonth() + offset, 1));
  const b = new Date(
    Date.UTC(now.getFullYear(), now.getMonth() + offset + 1, 0),
  );
  return [iso(a), iso(b)];
}

/** Costul de producție: ce s-a produs, costul pe unitate față de prețul planificat și din ce e făcut costul. */
export function ProductionCostScreen() {
  const { orgId, openTab } = useShell();
  const [[from, to], setPeriod] = useState<[string, string]>(monthBounds());
  const [r, setR] = useState<Report | null>(null);
  const { error, info, run } = useAction();

  const load = useCallback(
    () =>
      run(async () => {
        setR(
          await api<Report>(
            `/organizations/${orgId}/depozit/production-cost?date_from=${from}&date_to=${to}`,
          ),
        );
      }),
    [orgId, from, to, run],
  );
  useEffect(() => void load(), [load]);

  return (
    <>
      <h1>Costul de producție</h1>
      <div className="hint">
        Din rapoartele de producție înregistrate: cât s-a produs și cât a costat
        o unitate. Structura arată ce s-a trecut pe 811 (materiale, salarii,
        amortizare, energie…). Ca să se calculeze singur, lăsați suma produsului
        goală în raportul de producție.
      </div>
      <div className="bar">
        <button className="b" onClick={() => setPeriod(monthBounds(-1))}>
          Luna trecută
        </button>
        <button className="b" onClick={() => setPeriod(monthBounds())}>
          Luna aceasta
        </button>
        <label>
          De la{" "}
          <input
            type="date"
            value={from}
            onChange={(e) => setPeriod([e.target.value, to])}
          />
        </label>
        <label>
          până la{" "}
          <input
            type="date"
            value={to}
            onChange={(e) => setPeriod([from, e.target.value])}
          />
        </label>
        <button className="b" onClick={() => openTab(tabForLink("Producție"))}>
          Rapoartele de producție
        </button>
      </div>
      <Messages error={error} info={info} />
      {r && (
        <>
          {r.notes.length > 0 && (
            <div className="hint">
              {r.notes.map((n) => (
                <div key={n}>{n}</div>
              ))}
            </div>
          )}
          {r.products.length > 0 && (
            <table className="grid">
              <thead>
                <tr>
                  <th>Produsul</th>
                  <th className="num">Cantitatea</th>
                  <th className="num">Costul total</th>
                  <th className="num">Cost pe unitate</th>
                  <th className="num">Preț planificat</th>
                  <th className="num">Abatere</th>
                </tr>
              </thead>
              <tbody>
                {r.products.map((p) => {
                  const v =
                    p.variance_percent != null
                      ? Number(p.variance_percent)
                      : null;
                  return (
                    <tr key={p.stock_item_id}>
                      <td>
                        {p.name}
                        {p.code && <small className="muted"> · {p.code}</small>}
                      </td>
                      <td className="num">
                        {Number(p.quantity).toLocaleString("ro-MD")}{" "}
                        {p.unit ?? ""}
                      </td>
                      <td className="num">{money(p.cost)}</td>
                      <td className="num">
                        <b>{p.unit_cost != null ? money(p.unit_cost) : "—"}</b>
                      </td>
                      <td className="num">
                        {p.planned_price != null ? money(p.planned_price) : "—"}
                      </td>
                      <td
                        className={`num ${v != null && v >= 10 ? "error" : ""}`}
                      >
                        {v != null ? `${v > 0 ? "+" : ""}${v}%` : "—"}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
          <h2>Din ce e făcut costul</h2>
          {r.structure.length === 0 ? (
            <p className="muted">Pe 811 nu s-au trecut costuri în perioadă.</p>
          ) : (
            <>
              <div
                style={{
                  display: "flex",
                  height: 14,
                  borderRadius: 4,
                  overflow: "hidden",
                  margin: "6px 0 10px",
                }}
              >
                {r.structure.map((s) => (
                  <i
                    key={s.key}
                    title={`${s.label}: ${s.percent}%`}
                    style={{
                      width: `${s.percent}%`,
                      background: COLORS[s.key] ?? "#8c959f",
                    }}
                  />
                ))}
              </div>
              <table className="grid">
                <tbody>
                  {r.structure.map((s) => (
                    <tr key={s.key}>
                      <td>
                        <span
                          style={{
                            display: "inline-block",
                            width: 10,
                            height: 10,
                            borderRadius: 2,
                            marginRight: 6,
                            background: COLORS[s.key] ?? "#8c959f",
                          }}
                        />
                        {s.label}
                      </td>
                      <td className="num">{money(s.amount)}</td>
                      <td className="num">{s.percent}%</td>
                    </tr>
                  ))}
                  <tr>
                    <td>
                      <b>Total costuri pe 811</b>
                    </td>
                    <td className="num">
                      <b>{money(r.costs_811)}</b>
                    </td>
                    <td />
                  </tr>
                  <tr>
                    <td>Trecut în produse</td>
                    <td className="num">{money(r.produced)}</td>
                    <td />
                  </tr>
                  <tr>
                    <td>Rămas pe 811 la sfârșitul perioadei</td>
                    <td className="num">{money(r.left_811)}</td>
                    <td />
                  </tr>
                </tbody>
              </table>
            </>
          )}
        </>
      )}
    </>
  );
}
