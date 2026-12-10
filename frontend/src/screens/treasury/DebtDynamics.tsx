import { useState } from "react";
import { api } from "../../api/client";
import { day, money, today } from "../../lib/format";
import { useAction } from "../../lib/useAction";
import { useShell } from "../../shell/tabs";
import { Messages } from "../admin/Messages";

interface Data { periods: string[]; rows: { name: string; opening: string; balances: string[] }[]; totals: string[]; total_opening: string }

/** Dinamica datoriilor (1C ДинамикаЗадолженностиПокупателей / ...Поставщикам): soldul pe contrapartide la sfârșitul fiecărei perioade. */
export function DebtDynamics({ kind }: { kind: "customers" | "suppliers" }) {
  const { orgId } = useShell();
  const [f, setF] = useState({ from: `${today().slice(0, 4)}-01-01`, to: today(), step: "month", exclude: "" });
  const [d, setD] = useState<Data | null>(null);
  const { busy, error, run } = useAction();
  const load = () => run(async () => setD(await api<Data>(`/organizations/${orgId}/treasury/reports/debt-dynamics?date_from=${f.from}&date_to=${f.to}&kind=${kind}&step=${f.step}&exclude=${encodeURIComponent(f.exclude)}`)));
  return (
    <>
      <h1>{kind === "customers" ? "Dinamica datoriilor cumpărătorilor" : "Dinamica datoriilor către furnizori"}</h1>
      <Messages error={error} info={null} />
      <div className="form">
        <label htmlFor="dd-f">De la</label><input id="dd-f" type="date" value={f.from} onChange={(e) => setF({ ...f, from: e.target.value })} />
        <label htmlFor="dd-t">Până la</label><input id="dd-t" type="date" value={f.to} onChange={(e) => setF({ ...f, to: e.target.value })} />
        <label htmlFor="dd-s">Periodicitate</label>
        <select id="dd-s" value={f.step} onChange={(e) => setF({ ...f, step: e.target.value })}>
          <option value="month">Lună</option><option value="quarter">Trimestru</option><option value="half">Semestru</option><option value="year">An</option>
        </select>
        <label htmlFor="dd-x">Conturi excluse (ex. 537, 225)</label><input id="dd-x" value={f.exclude} onChange={(e) => setF({ ...f, exclude: e.target.value })} />
        <button type="button" disabled={busy} onClick={load}>Generează</button>
      </div>
      {d && (
        <table>
          <thead><tr><th>Contrapartida</th><th className="num">Sold inițial</th>{d.periods.map((p) => <th key={p} className="num">{day(p)}</th>)}</tr></thead>
          <tbody>
            {d.rows.map((r) => <tr key={r.name}><td>{r.name}</td><td className="num">{money(r.opening)}</td>{r.balances.map((b, i) => <td key={i} className="num">{money(b)}</td>)}</tr>)}
            <tr><th>Total</th><th className="num">{money(d.total_opening)}</th>{d.totals.map((t, i) => <th key={i} className="num">{money(t)}</th>)}</tr>
          </tbody>
        </table>
      )}
    </>
  );
}
