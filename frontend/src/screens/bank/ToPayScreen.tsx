import { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "../../api/client";
import { useAction } from "../../lib/useAction";
import { day, money, today } from "../../lib/format";
import { POSTING_ROLES, can, tabForLink, useShell } from "../../shell/tabs";
import { Messages } from "../admin/Messages";

interface Inv {
  document_id: string;
  counterparty_name: string;
  series: string | null;
  doc_number: string | null;
  doc_date: string | null;
  total: string;
  paid: string;
  remaining: string;
  has_iban: boolean;
  budget_warnings: string[];
}
interface Acc {
  bank_account_id: string;
  label: string;
  currency: string;
  balance: string | null;
}
interface Data {
  invoices: Inv[];
  accounts: Acc[];
  total: string;
}

/** Plăți de făcut: facturile primite neachitate, de la toți furnizorii; bifați, alegeți contul (oricare din conturile
 *  firmei, cu soldul lui) — programul face ordinele de plată cu destinația completată, gata de trimis în bancă. */
export function ToPayScreen() {
  const { orgId, role, openTab } = useShell();
  const [d, setD] = useState<Data | null>(null);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [amounts, setAmounts] = useState<Record<string, string>>({});
  const [accountId, setAccountId] = useState("");
  const [date, setDate] = useState(today());
  const [q, setQ] = useState("");
  const { busy, error, info, run } = useAction();
  const base = `/organizations/${orgId}/payment-orders/to-pay`;
  const allowed = can(role, POSTING_ROLES);

  const load = useCallback(
    () =>
      run(async () => {
        const data = await api<Data>(base);
        setD(data);
        setPicked(new Set());
        setAmounts({});
        setAccountId((cur) => cur || data.accounts[0]?.bank_account_id || "");
      }),
    [base, run],
  );
  useEffect(() => void load(), [load]);

  const sum = useMemo(
    () =>
      (d?.invoices ?? [])
        .filter((i) => picked.has(i.document_id))
        .reduce((s, i) => s + Number(amounts[i.document_id] || i.remaining), 0),
    [d, picked, amounts],
  );
  const acc = d?.accounts.find((a) => a.bank_account_id === accountId);
  const short = acc?.balance != null && sum > Number(acc.balance);

  const toggle = (id: string) =>
    setPicked((p) => {
      const n = new Set(p);
      if (n.has(id)) n.delete(id);
      else n.add(id);
      return n;
    });

  const make = () =>
    run(async () => {
      const items = (d?.invoices ?? [])
        .filter((i) => picked.has(i.document_id))
        .map((i) => ({
          invoice_document_id: i.document_id,
          amount: amounts[i.document_id]?.replace(",", ".") || null,
        }));
      const r = await api<{ created: unknown[]; errors: string[] }>(base, {
        method: "POST",
        body: { bank_account_id: accountId, doc_date: date, items },
      });
      await load();
      if (r.errors.length)
        throw new Error(
          `${r.created.length} ordine făcute. Probleme: ${r.errors.join("; ")}`,
        );
      return `${r.created.length} ordine de plată făcute. Le trimiteți în bancă din „Export ordine de plată”.`;
    });

  if (!d) return <h1>Plăți de făcut</h1>;
  const shown = d.invoices.filter(
    (i) =>
      !q.trim() ||
      `${i.counterparty_name} ${i.series ?? ""}${i.doc_number ?? ""}`
        .toLowerCase()
        .includes(q.trim().toLowerCase()),
  );
  return (
    <>
      <h1>Plăți de făcut</h1>
      <div className="hint">
        Facturile primite înregistrate, încă neachitate. Bifați ce plătiți azi,
        alegeți contul — se fac ordinele de plată cu destinația completată
        (numărul facturii, TVA). Apoi „Export ordine de plată” → fișierul pentru
        bancă.
      </div>
      <div className="bar">
        <label>
          Din contul{" "}
          <select
            value={accountId}
            onChange={(e) => setAccountId(e.target.value)}
            aria-label="Contul plătitor"
          >
            {d.accounts.length === 0 && (
              <option value="">— adăugați un cont bancar —</option>
            )}
            {d.accounts.map((a) => (
              <option key={a.bank_account_id} value={a.bank_account_id}>
                {a.label}
                {a.balance != null ? ` — sold ${money(a.balance)}` : ""}
              </option>
            ))}
          </select>
        </label>
        <input
          placeholder="Caută furnizorul sau factura"
          value={q}
          onChange={(e) => setQ(e.target.value)}
          aria-label="Caută"
        />
        <label>
          Data{" "}
          <input
            type="date"
            value={date}
            onChange={(e) => setDate(e.target.value)}
          />
        </label>
        <b>
          Bifat: {money(String(sum.toFixed(2)))}{" "}
          {short && (
            <span className="error"> — mai mult decât soldul contului</span>
          )}
        </b>
        {allowed && (
          <button
            className="b primary"
            disabled={busy || picked.size === 0 || !accountId}
            onClick={make}
          >
            Fă ordinele de plată
          </button>
        )}
        <button
          className="b"
          onClick={() => openTab(tabForLink("Export ordine de plată"))}
        >
          Export ordine de plată
        </button>
      </div>
      <Messages error={error} info={info} />
      {d.invoices.length === 0 ? (
        <p className="muted">Nicio factură primită neachitată.</p>
      ) : (
        <table className="grid">
          <thead>
            <tr>
              <th>
                <input
                  type="checkbox"
                  aria-label="Toate"
                  checked={
                    shown.length > 0 &&
                    shown.every((i) => picked.has(i.document_id))
                  }
                  onChange={(e) =>
                    setPicked(
                      e.target.checked
                        ? new Set(d.invoices.map((i) => i.document_id))
                        : new Set(),
                    )
                  }
                />
              </th>
              <th>Furnizorul</th>
              <th>Factura</th>
              <th>Data</th>
              <th className="num">Suma</th>
              <th className="num">Achitat</th>
              <th className="num">De plătit</th>
              <th>IBAN</th>
            </tr>
          </thead>
          <tbody>
            {shown.map((i) => (
              <tr key={i.document_id}>
                <td>
                  <input
                    type="checkbox"
                    checked={picked.has(i.document_id)}
                    onChange={() => toggle(i.document_id)}
                    aria-label="Plătesc"
                  />
                </td>
                <td>
                  {i.counterparty_name}
                  {i.budget_warnings.length > 0 && (
                    <div className="error" title="Bugete pe cheltuieli">
                      ⚠ {i.budget_warnings.join("; ")}
                    </div>
                  )}
                </td>
                <td>
                  {i.series}
                  {i.doc_number}
                </td>
                <td>{i.doc_date ? day(i.doc_date) : ""}</td>
                <td className="num">{money(i.total)}</td>
                <td className="num">{money(i.paid)}</td>
                <td className="num">
                  <input
                    className="num"
                    style={{ width: "8em" }}
                    placeholder={i.remaining}
                    value={amounts[i.document_id] ?? ""}
                    onChange={(e) =>
                      setAmounts((a) => ({
                        ...a,
                        [i.document_id]: e.target.value,
                      }))
                    }
                    aria-label="Suma de plătit"
                  />
                </td>
                <td>
                  {i.has_iban ? "✓" : <span className="error">lipsește</span>}
                </td>
              </tr>
            ))}
          </tbody>
          <tfoot>
            <tr>
              <td colSpan={6}>Total de plătit</td>
              <td className="num">
                <b>{money(d.total)}</b>
              </td>
              <td />
            </tr>
          </tfoot>
        </table>
      )}
    </>
  );
}
