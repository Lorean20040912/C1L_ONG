import { useState } from "react";
import { api } from "../../api/client";
import { useCatalogs } from "../../catalog/useCatalogs";
import { day, money, today } from "../../lib/format";
import { useOrgApi } from "../l8/ui";

interface Order {
  document_id: string;
  number: string | null;
  date: string | null;
  amount: string;
  kind: string;
  is_posted: boolean;
  purpose: string | null;
}
interface Row {
  year: number;
  month: number;
  tax_kind: string;
  calculated: string;
  paid: string;
  difference: string;
  issues: string[];
  orders: Order[];
}
const KIND: Record<string, string> = { income_tax: "Impozit pe venit", cnas: "CNAS", cnam: "CNAM" };

/** Impozitele pe salarii calculate vs. plătite: găsește ordinele greșite (sumă, cod, înregistrare) și le corectează. */
export function TaxSettlements() {
  const [year, setYear] = useState(new Date().getFullYear());
  const { data, error, reload, orgId } = useOrgApi<Row[]>(`/tax-settlements/${year}`, [year]);
  const { catalogs } = useCatalogs(orgId);
  const banks = catalogs.bankAccounts.filter((b) => b.currency === "MDL");
  const [bank, setBank] = useState("");
  const [msg, setMsg] = useState<string | null>(null);
  const base = `/organizations/${orgId}/tax-settlements`;

  async function act(fn: () => Promise<string>) {
    try {
      setMsg(await fn());
      reload();
    } catch (e) {
      setMsg((e as Error).message);
    }
  }
  const reclassify = (o: Order, r: Row, kind: string) =>
    act(async () => {
      await api(`${base}/reclassify`, { method: "POST", body: { document_id: o.document_id, tax_kind: kind, year: r.year, month: r.month } });
      return `Ordinul nr. ${o.number ?? "—"} e acum plată de ${KIND[kind]} pe ${String(r.month).padStart(2, "0")}.${r.year} și a fost reînregistrat.`;
    });
  const difference = (r: Row) =>
    act(async () => {
      const b = bank || banks[0]?.id;
      if (!b) throw new Error("Alegeți contul bancar în MDL");
      const res = await api<{ amount: string }>(`${base}/difference`, { method: "POST", body: { tax_kind: r.tax_kind, year: r.year, month: r.month, bank_account_id: b, doc_date: today() } });
      return `S-a creat ordinul de plată pentru diferență: ${money(res.amount)} lei (ciornă, în Ordine de plată).`;
    });

  return (
    <>
      <h1>Decontări cu bugetul pe salarii</h1>
      <p className="muted">Impozitul pe venit, CNAS și CNAM calculate în luna salariului, comparate cu ordinele de plată (inclusiv cele introduse de mână sau din extras). Greșelile se corectează de aici, iar înregistrările se refac.</p>
      <div className="bar">
        <label>Anul <input className="b" type="number" value={year} onChange={(e) => setYear(Number(e.target.value))} style={{ width: 90 }} /></label>
        <label>Contul pentru diferențe{" "}
          <select value={bank} onChange={(e) => setBank(e.target.value)}>
            {banks.map((b) => <option key={b.id} value={b.id}>{b.bank_name ?? ""} {b.iban}</option>)}
          </select>
        </label>
      </div>
      {(error || msg) && <p className={error ? "error" : "muted"} role="status">{error ?? msg}</p>}
      <table className="grid">
        <thead>
          <tr><th>Luna</th><th>Obligația</th><th className="num">Calculat</th><th className="num">Plătit</th><th className="num">Diferența</th><th>Ordine</th><th>Ce e greșit</th></tr>
        </thead>
        <tbody>
          {(data ?? []).map((r) => {
            const diff = Number(r.difference);
            return (
              <tr key={`${r.month}-${r.tax_kind}`} style={{ verticalAlign: "top" }}>
                <td>{String(r.month).padStart(2, "0")}.{r.year}</td>
                <td>{KIND[r.tax_kind]}</td>
                <td className="num">{money(r.calculated)}</td>
                <td className="num">{money(r.paid)}</td>
                <td className={`num ${diff < 0 ? "late" : ""}`}>{diff === 0 ? "—" : money(r.difference)}</td>
                <td>
                  {r.orders.map((o) => (
                    <div key={o.document_id}>
                      nr. {o.number ?? "—"} din {day(o.date)}: {money(o.amount)}{o.is_posted ? "" : " (neînregistrat)"}
                      {o.kind !== "grouped_tax" && <span className="late"> obișnuit</span>}
                      <select aria-label="Reclasifică" value="" onChange={(e) => e.target.value && reclassify(o, r, e.target.value)} style={{ marginLeft: 6 }}>
                        <option value="">corectează ca…</option>
                        {Object.entries(KIND).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
                      </select>
                    </div>
                  ))}
                </td>
                <td>
                  {r.issues.map((i) => <div key={i}>{i}</div>)}
                  {diff < 0 && <button className="b" onClick={() => difference(r)}>Ordin pentru diferență</button>}
                </td>
              </tr>
            );
          })}
          {data && data.length === 0 && <tr><td colSpan={7} className="muted">Nu există salarii calculate în acest an.</td></tr>}
        </tbody>
      </table>
    </>
  );
}
